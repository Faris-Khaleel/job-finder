"""Prometheus text-format metrics (no external dependency).

Counters live in-process and reset on restart; gauges are read from the
database at scrape time. No personal data is exposed here.
"""

from __future__ import annotations

import threading
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Company,
    DiscoveryRun,
    DiscoveryTask,
    Person,
    ProviderUsage,
)

_lock = threading.Lock()
_counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}


def inc(name: str, amount: float = 1.0, **labels: str) -> None:
    key = (name, tuple(sorted(labels.items())))
    with _lock:
        _counters[key] = _counters.get(key, 0.0) + amount


def snapshot() -> dict[str, Any]:
    with _lock:
        return {"counters": dict(_counters)}


def reset() -> None:
    with _lock:
        _counters.clear()


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _line(name: str, value: float, labels: dict[str, str] | None = None) -> str:
    if labels:
        rendered = ",".join(f'{k}="{_escape_label(str(v))}"' for k, v in sorted(labels.items()))
        return f"{name}{{{rendered}}} {value}"
    return f"{name} {value}"


def render(db: Session) -> str:
    lines: list[str] = []

    def metric(
        name: str, kind: str, help_text: str, samples: list[tuple[Any, dict[str, str] | None]]
    ):
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {kind}")
        for value, labels in samples:
            lines.append(_line(name, value, labels))

    metric(
        "leadforge_companies_total",
        "gauge",
        "Companies in the database",
        [(db.scalar(select(func.count(Company.id))) or 0, None)],
    )
    metric(
        "leadforge_people_total",
        "gauge",
        "People in the database",
        [(db.scalar(select(func.count(Person.id))) or 0, None)],
    )
    approved = db.scalar(
        select(func.count(Person.id)).where(
            Person.review_status == "approved",
            Person.outreach_status == "approved",
            Person.suppressed.is_(False),
        )
    )
    metric(
        "leadforge_people_approved_total",
        "gauge",
        "People with both review and outreach approved",
        [(approved or 0, None)],
    )
    task_samples = []
    for status in ("pending", "running", "failed"):
        count = db.scalar(
            select(func.count(DiscoveryTask.id)).where(DiscoveryTask.status == status)
        )
        task_samples.append((count or 0, {"status": status}))
    metric("leadforge_tasks_total", "gauge", "Discovery tasks by status", task_samples)
    active_runs = db.scalar(
        select(func.count(DiscoveryRun.id)).where(DiscoveryRun.status.in_(["pending", "running"]))
    )
    metric(
        "leadforge_runs_active_total",
        "gauge",
        "Runs pending or running",
        [(active_runs or 0, None)],
    )
    usage_rows = db.execute(
        select(
            ProviderUsage.provider,
            func.count(ProviderUsage.id),
            func.coalesce(func.sum(ProviderUsage.cost_usd), 0.0),
        ).group_by(ProviderUsage.provider)
    ).all()
    metric(
        "leadforge_provider_requests_total",
        "gauge",
        "Provider calls recorded in provider_usage (may shrink after retention purge)",
        [(requests, {"provider": provider}) for provider, requests, _ in usage_rows],
    )
    metric(
        "leadforge_provider_cost_usd_total",
        "gauge",
        "Recorded provider spend in USD (may shrink after retention purge)",
        [(round(float(cost), 6), {"provider": provider}) for provider, _, cost in usage_rows],
    )

    snap = snapshot()["counters"]
    grouped: dict[str, list[tuple[float, dict[str, str] | None]]] = {}
    for (name, labels), value in sorted(snap.items()):
        grouped.setdefault(name, []).append((value, dict(labels) if labels else None))
    for name, samples in grouped.items():
        metric(name, "counter", "In-process HTTP counter", samples)
    return "\n".join(lines) + "\n"
