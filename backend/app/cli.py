"""Operator CLI.

Examples::

    leadforge serve --reload
    leadforge worker
    leadforge run --campaign <uuid>
    leadforge run --company <uuid>
    leadforge seed
    leadforge status
"""

from __future__ import annotations

import logging
import os
import socket
import time
import uuid

import typer
from rich.console import Console
from rich.table import Table
from sqlalchemy import func, select

from app.config import get_settings
from app.db import SessionLocal
from app.models import (
    Campaign,
    Company,
    DiscoveryRun,
    Person,
    ProviderUsage,
)
from app.pipeline.runner import (
    create_run,
    execute_run_sync,
    process_next,
    reclaim_stale_tasks,
)
from app.services.dedupe import find_or_create_company

app = typer.Typer(add_completion=False, help="LeadForge operator commands")
console = Console()

SEED_COMPANIES = [
    ("Tabby", "tabby.ai", "Fintech"),
    ("Tamara", "tamara.co", "Fintech"),
    ("NymCard", "nymcard.com", "Fintech"),
    ("Wio", "wio.io", "Banking"),
    ("Careem", "careem.com", "Mobility"),
    ("Talabat", "talabat.com", "Delivery"),
    ("Property Finder", "propertyfinder.ae", "PropTech"),
    ("Bayut", "bayut.com", "PropTech"),
    ("Astra Tech", "astratech.ae", "Fintech"),
    ("Justlife", "justlife.com", "Home services"),
]


def _configure_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


@app.command()
def serve(
    # Containers must listen on all interfaces; publish only the needed ports.
    host: str = typer.Option("0.0.0.0", help="Bind address"),  # noqa: S104
    port: int = typer.Option(8000, help="Port"),
    reload: bool = typer.Option(False, "--reload", help="Auto-reload for development"),
) -> None:
    """Run the API server."""
    import uvicorn

    uvicorn.run("app.main:app", host=host, port=port, reload=reload, log_level="info")


@app.command()
def worker(
    once: bool = typer.Option(False, "--once", help="Process available tasks then exit"),
    verbose: bool = typer.Option(False, "--verbose"),
) -> None:
    """Run the background task worker (DB-backed queue)."""
    _configure_logging(verbose)
    settings = get_settings()
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    console.print(f"[bold]worker[/] {worker_id} polling every {settings.worker_poll_seconds}s")
    processed = 0
    last_reclaim = 0.0
    while True:
        db = SessionLocal()
        try:
            now = time.monotonic()
            if now - last_reclaim > 60:
                reclaimed = reclaim_stale_tasks(db)
                if reclaimed:
                    console.print(f"reclaimed {reclaimed} stale task(s)")
                last_reclaim = now
            did_work = process_next(db, worker_id)
            if did_work:
                processed += 1
            elif once:
                if processed == 0:
                    console.print("no pending tasks")
                break
            else:
                time.sleep(settings.worker_poll_seconds)
        except KeyboardInterrupt:
            console.print("\nstopping worker")
            break
        finally:
            db.close()
    console.print(f"processed {processed} task(s)")


@app.command()
def run(
    campaign: uuid.UUID | None = typer.Option(None, help="Campaign id"),
    company: uuid.UUID | None = typer.Option(None, help="Company id"),
    start_stage: str | None = typer.Option(None, help="Resume from a specific stage"),
    wait: bool = typer.Option(True, help="Block until the run finishes"),
) -> None:
    """Create and (by default) execute a discovery run."""
    _configure_logging()
    db = SessionLocal()
    try:
        discovery_run = create_run(
            db,
            campaign_id=campaign,
            company_id=company,
            start_stage=start_stage,
            triggered_by="cli",
        )
        db.commit()
        db.refresh(discovery_run)
        console.print(f"run {discovery_run.id} created")
        if wait:
            finished = execute_run_sync(db, discovery_run.id)
            console.print(
                f"run {finished.id} {finished.status} "
                f"in {(finished.finished_at - finished.started_at).total_seconds():.1f}s"
                if finished.started_at and finished.finished_at
                else f"run {finished.id} {finished.status}"
            )
            if finished.error:
                console.print(f"[red]{finished.error}[/]")
                raise typer.Exit(code=1)
    finally:
        db.close()


@app.command()
def seed() -> None:
    """Insert the ten UAE POC companies (idempotent, deduped by domain)."""
    _configure_logging()
    db = SessionLocal()
    created = 0
    try:
        for name, domain, industry in SEED_COMPANIES:
            company, is_new = find_or_create_company(
                db,
                name=name,
                domain=domain,
                website_url=f"https://{domain}",
                source_url="operator:seed",
                source_type="manual",
                confidence=0.95,
            )
            company.industry = company.industry or industry
            created += int(is_new)
        db.commit()
        total = db.scalar(select(func.count(Company.id))) or 0
        console.print(f"seeded {created} new company/companies ({total} total)")
    finally:
        db.close()


@app.command()
def status() -> None:
    """Show table counts, recent runs and provider usage."""
    db = SessionLocal()
    try:
        table = Table(title="LeadForge status")
        table.add_column("Entity")
        table.add_column("Count", justify="right")
        for label, model in [
            ("Companies", Company),
            ("People", Person),
            ("Campaigns", Campaign),
            ("Runs", DiscoveryRun),
        ]:
            table.add_row(label, str(db.scalar(select(func.count(model.id))) or 0))
        console.print(table)

        rows = db.scalars(
            select(DiscoveryRun).order_by(DiscoveryRun.created_at.desc()).limit(10)
        ).all()
        if rows:
            runs = Table(title="Recent runs")
            runs.add_column("Id")
            runs.add_column("Status")
            runs.add_column("Started")
            runs.add_column("Stats")
            for item in rows:
                stats = item.stats or {}
                runs.add_row(
                    str(item.id)[:8],
                    item.status,
                    item.created_at.strftime("%Y-%m-%d %H:%M"),
                    f"{stats.get('tasks_completed', 0)}/{stats.get('tasks_total', 0)} tasks",
                )
            console.print(runs)

        usage = db.execute(
            select(
                ProviderUsage.provider,
                func.count(ProviderUsage.id),
                func.coalesce(func.sum(ProviderUsage.cost_usd), 0.0),
            ).group_by(ProviderUsage.provider)
        ).all()
        if usage:
            providers = Table(title="Provider usage (all time)")
            providers.add_column("Provider")
            providers.add_column("Requests", justify="right")
            providers.add_column("Cost USD", justify="right")
            for name, count, cost in usage:
                providers.add_row(name, str(count), f"{float(cost):.4f}")
            console.print(providers)
    finally:
        db.close()


if __name__ == "__main__":
    app()
