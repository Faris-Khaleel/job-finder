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
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table
from sqlalchemy import func, select

from app.config import get_settings
from app.db import SessionLocal
from app.models import (
    Campaign,
    CandidateProfile,
    Company,
    DiscoveryRun,
    JobCV,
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
    from app.logging_config import configure_logging

    configure_logging(logging.DEBUG if verbose else logging.INFO, json_format=True)


@app.command()
def serve(
    # Containers must listen on all interfaces; publish only the needed ports.
    host: str = typer.Option("0.0.0.0", help="Bind address"),  # noqa: S104
    port: int = typer.Option(8000, help="Port"),
    reload: bool = typer.Option(False, "--reload", help="Auto-reload for development"),
) -> None:
    """Run the API server."""
    import uvicorn

    _configure_logging()
    # Keep our JSON handler instead of uvicorn's default text formatter.
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
        log_config=None,
    )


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
            if now - last_reclaim > settings.worker_maintenance_seconds:
                from app.services.automation import run_maintenance
                from app.services.retention import purge_expired
                from app.services.scheduler import schedule_due_campaigns
                from app.services.schedules import (
                    ensure_default_schedules,
                    schedule_due_runs,
                )

                reclaimed = reclaim_stale_tasks(db)
                if reclaimed:
                    console.print(f"reclaimed {reclaimed} stale task(s)")
                scheduled = schedule_due_campaigns(db)
                if scheduled:
                    console.print(f"scheduled {len(scheduled)} campaign run(s)")
                ensure_default_schedules(db)
                platform_runs = schedule_due_runs(db)
                if platform_runs:
                    console.print(f"scheduled {len(platform_runs)} platform run(s)")
                maintenance = run_maintenance(db)
                if (
                    maintenance["expired_jobs"]
                    or maintenance["followups_marked"]
                    or maintenance["expired_applications"]
                ):
                    console.print(
                        "maintenance: "
                        f"{maintenance['expired_jobs']} expired job(s), "
                        f"{maintenance['followups_marked']} follow-up(s) due, "
                        f"{maintenance['pending_followups']} pending"
                    )
                purged = purge_expired(db)
                if purged.people_deleted or purged.provider_usage_deleted:
                    console.print(
                        f"purged {purged.people_deleted} stale people, "
                        f"{purged.provider_usage_deleted} usage rows"
                    )
                db.commit()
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
def purge(
    days: int | None = typer.Option(None, help="Override RETENTION_DAYS"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Report without deleting"),
) -> None:
    """Delete stale/unretained people, old evidence and old provider usage."""
    _configure_logging()
    from app.services.retention import purge_expired

    db = SessionLocal()
    try:
        report = purge_expired(db, retention_days=days, dry_run=dry_run)
        if not dry_run:
            db.commit()
        prefix = "would purge" if dry_run else "purged"
        console.print(
            f"{prefix}: {report.people_deleted} people, "
            f"{report.evidence_rows_deleted} evidence rows, "
            f"{report.provider_usage_deleted} provider-usage rows; "
            f"{report.companies_marked_stale} companies marked stale"
        )
    finally:
        db.close()


@app.command("import-cv")
def import_cv(
    profile: uuid.UUID = typer.Option(..., "--profile", help="Candidate profile id"),
    path: Path = typer.Option(
        ..., "--path", help="Markdown CV file", exists=True, dir_okay=False, readable=True
    ),
    name: str | None = typer.Option(None, "--name", help="CV display name"),
) -> None:
    """Import a Markdown base CV for a candidate profile."""
    _configure_logging()
    from app.services.cv_tailoring import import_base_cv

    db = SessionLocal()
    try:
        profile_row = db.get(CandidateProfile, profile)
        if profile_row is None:
            console.print(f"[red]candidate profile not found: {profile}[/]")
            raise typer.Exit(code=1)
        cv = import_base_cv(db, profile_row, path, name=name)
        db.commit()
        console.print(
            f"imported [bold]{cv.name}[/] ({len(cv.content_md or '')} chars) for profile {profile}"
        )
    finally:
        db.close()


@app.command("tailor-cvs")
def tailor_cvs(
    campaign: uuid.UUID | None = typer.Option(None, help="Campaign id"),
    profile: uuid.UUID | None = typer.Option(None, help="Candidate profile id"),
    min_score: float | None = typer.Option(None, help="Minimum match score"),
    limit: int | None = typer.Option(None, help="Max CVs to generate this run"),
    force: bool = typer.Option(False, "--force", help="Regenerate even if already current"),
) -> None:
    """Generate tailored PDF CVs for passing jobs."""
    _configure_logging()
    from app.services.cv_tailoring import tailor_batch

    db = SessionLocal()
    try:
        campaign_row = db.get(Campaign, campaign) if campaign else None
        if campaign and campaign_row is None:
            console.print(f"[red]campaign not found: {campaign}[/]")
            raise typer.Exit(code=1)
        outcome = tailor_batch(
            db,
            campaign=campaign_row,
            min_score=min_score,
            profile_id=profile,
            limit=limit,
            force=force,
        )
        db.commit()
        stats = outcome["stats"]
        console.print(
            f"tailored CVs: {stats['generated']} generated, "
            f"{stats['regenerated']} regenerated, {stats['skipped']} skipped, "
            f"{stats['failed']} failed ({stats['title_only']} title-only descriptions)"
        )
        if outcome["results"]:
            table = Table(title="Tailored CVs")
            table.add_column("Company")
            table.add_column("Title")
            table.add_column("Score", justify="right")
            table.add_column("Status")
            table.add_column("Desc")
            table.add_column("Method")
            table.add_column("Matched", justify="right")
            table.add_column("Missing", justify="right")
            for item in outcome["results"]:
                title = item["title"] or ""
                table.add_row(
                    item["company"] or "—",
                    title[:42],
                    f"{float(item['score']):.1f}",
                    item["status"],
                    item["description_source"] or "—",
                    item["method"],
                    str(len(item["matched"])),
                    str(len(item["missing"])),
                )
            console.print(table)
        if stats["errors"]:
            console.print(f"[yellow]{len(stats['errors'])} error(s):[/]")
            for entry in stats["errors"][:10]:
                console.print(f"  {entry['job_id']} {entry['title']}: {entry['error']}")
    finally:
        db.close()


@app.command("backfill-job-metadata")
def backfill_job_metadata() -> None:
    """Fill derived fingerprint/content hashes for pre-POC job rows."""
    from app.services.job_lifecycle import backfill_missing_job_hashes

    db = SessionLocal()
    try:
        stats = backfill_missing_job_hashes(db)
        db.commit()
        console.print(
            f"checked {stats['checked']} job(s); filled derived hashes for {stats['updated']}"
        )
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
            ("Tailored CVs", JobCV),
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
