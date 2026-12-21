from __future__ import annotations

import logging
import time
import traceback
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Campaign, DiscoveryRun, DiscoveryTask
from app.pipeline.context import ProviderBundle, build_providers
from app.pipeline.stages import STAGES, StageResult

ROOT_STAGE = "discover_companies"
AUTOMATED_STAGES = {
    "discover_jobs",
    "discover_job_listings",
    "scheduled_discovery",
    "watchlist_discovery",
    "autopilot_submissions",
    "reconcile_submissions",
    "email_sync",
    "daily_summary",
    "expire_jobs",
    "score_jobs",
}
logger = logging.getLogger("leadforge.pipeline")


def utcnow() -> datetime:
    return datetime.now(UTC)


def enqueue_task(
    db: Session,
    *,
    run_id,
    stage: str,
    task_type: str | None = None,
    company_id=None,
    payload: dict | None = None,
    idempotency_key: str | None = None,
) -> DiscoveryTask | None:
    key = idempotency_key or f"{run_id}:{stage}:{company_id or 'root'}"
    existing = db.scalar(select(DiscoveryTask).where(DiscoveryTask.idempotency_key == key))
    if existing:
        return existing
    task = DiscoveryTask(
        run_id=run_id,
        stage=stage,
        task_type=task_type or stage,
        company_id=company_id,
        payload=payload or {},
        idempotency_key=key,
        max_attempts=get_settings().task_max_attempts,
        available_at=utcnow(),
    )
    try:
        with db.begin_nested():
            db.add(task)
            db.flush()
    except IntegrityError:
        # Another worker inserted the same idempotency key first.
        return db.scalar(select(DiscoveryTask).where(DiscoveryTask.idempotency_key == key))
    return task


def create_run(
    db: Session,
    *,
    campaign_id=None,
    company_id=None,
    triggered_by: str = "manual",
    start_stage: str | None = None,
    payload: dict | None = None,
    schedule_id=None,
    scheduled_for: datetime | None = None,
    run_kind: str | None = None,
) -> DiscoveryRun:
    run = DiscoveryRun(
        campaign_id=campaign_id,
        status="pending",
        stage=start_stage or ROOT_STAGE,
        triggered_by=triggered_by,
        stats={"tasks_total": 0, "tasks_completed": 0, "tasks_failed": 0, "by_stage": {}},
        schedule_id=schedule_id,
        scheduled_for=scheduled_for,
        run_kind=run_kind,
    )
    db.add(run)
    db.flush()
    stage = start_stage or ROOT_STAGE
    task_payload: dict = dict(payload or {})
    if campaign_id:
        task_payload["campaign_id"] = str(campaign_id)
    if company_id:
        task_payload["company_id"] = str(company_id)
    if company_id and not start_stage:
        # Company-scoped run: the whole per-company chain starts here.
        enqueue_task(
            db, run_id=run.id, stage="enrich_company", company_id=company_id, payload=task_payload
        )
        enqueue_task(
            db, run_id=run.id, stage="discover_jobs", company_id=company_id, payload=task_payload
        )
    else:
        enqueue_task(
            db,
            run_id=run.id,
            stage=stage,
            company_id=company_id,
            payload=task_payload,
            idempotency_key=f"{run.id}:{stage}:{company_id or 'root'}",
        )
    if campaign_id:
        campaign = db.get(Campaign, campaign_id)
        if campaign:
            campaign.last_run_at = utcnow()
    db.flush()
    return run


def claim_task(db: Session, worker_id: str, *, run_id=None) -> DiscoveryTask | None:
    """Claim one pending task. Uses SKIP LOCKED on PostgreSQL."""
    now = utcnow()
    stmt = (
        select(DiscoveryTask)
        .where(DiscoveryTask.status == "pending", DiscoveryTask.available_at <= now)
        .order_by(DiscoveryTask.created_at)
        .limit(1)
    )
    if run_id is not None:
        stmt = stmt.where(DiscoveryTask.run_id == run_id)
    task = None
    try:
        task = db.scalar(stmt.with_for_update(skip_locked=True))
    except (OperationalError, NotImplementedError):
        task = db.scalar(stmt)

    if task is None:
        return None
    task.status = "running"
    task.attempts += 1
    task.locked_at = now
    task.locked_by = worker_id
    task.started_at = task.started_at or now
    db.commit()
    return task


def reclaim_stale_tasks(db: Session, older_than_minutes: int = 15) -> int:
    cutoff = utcnow() - timedelta(minutes=older_than_minutes)
    tasks = db.scalars(
        select(DiscoveryTask).where(
            DiscoveryTask.status == "running", DiscoveryTask.locked_at < cutoff
        )
    ).all()
    failed_runs: set = set()
    for task in tasks:
        task.status = "pending"
        task.locked_at = None
        task.locked_by = None
        if task.attempts >= task.max_attempts:
            task.status = "failed"
            task.finished_at = utcnow()
            task.error = (task.error or "") + " | reclaimed after timeout"
            failed_runs.add(task.run_id)
    db.commit()
    for run_id in failed_runs:
        check_run_completion(db, run_id)
    return len(tasks)


def execute_task(
    db: Session,
    task: DiscoveryTask,
    providers: ProviderBundle | None = None,
) -> StageResult | None:
    from app.logging_config import log_context

    with log_context(run_id=str(task.run_id), task_id=str(task.id), stage=task.stage):
        return _execute_task(db, task, providers)


def _execute_task(
    db: Session,
    task: DiscoveryTask,
    providers: ProviderBundle | None = None,
) -> StageResult | None:
    run = db.get(DiscoveryRun, task.run_id)
    if run and run.cancel_requested:
        task.status = "skipped"
        task.finished_at = utcnow()
        db.commit()
        return None
    if task.stage in AUTOMATED_STAGES:
        from app.services.automation_policy import automation_halted

        if automation_halted(db):
            task.status = "skipped"
            task.error = "halted by global emergency stop"
            task.finished_at = utcnow()
            db.commit()
            return None

    if run and run.status in {"pending", "completed"}:
        run.status = "running"
        if run.started_at is None:
            run.started_at = utcnow()
    handler = STAGES.get(task.stage)
    if handler is None:
        task.status = "failed"
        task.error = f"unknown stage {task.stage}"
        task.finished_at = utcnow()
        db.commit()
        return None

    providers = providers or build_providers(run_id=task.run_id)
    logger.info("task started", extra={"extra_fields": {"company_id": str(task.company_id or "")}})
    try:
        result = handler(db, providers, task)
        # A cancel may arrive while a long stage is running. Discard its work
        # and do not enqueue follow-ups once cancellation is requested.
        db.refresh(run)
        if run.cancel_requested:
            db.rollback()
            task = db.get(DiscoveryTask, task.id)
            task.status = "skipped"
            task.finished_at = utcnow()
            db.commit()
            return None
        for follow in result.next_tasks:
            enqueue_task(
                db,
                run_id=task.run_id,
                stage=follow["stage"],
                task_type=follow.get("task_type"),
                company_id=follow.get("company_id"),
                payload=follow.get("payload") or {},
            )
        task.status = "completed"
        task.result = {"stats": result.stats, "note": result.note}
        task.finished_at = utcnow()
        task.error = None
        db.commit()
        _update_run_stats(db, task, result.stats, success=True)
        logger.info("task completed", extra={"extra_fields": {"stats": result.stats}})
        return result
    except Exception as exc:
        logger.exception("task failed: %s", exc)
        db.rollback()
        task = db.get(DiscoveryTask, task.id)
        settings = get_settings()
        task.error = f"{type(exc).__name__}: {exc}"[:4000]
        task.result = {"traceback": traceback.format_exc()[-4000:]}
        if task.attempts >= task.max_attempts:
            task.status = "failed"
            task.finished_at = utcnow()
        else:
            task.status = "pending"
            delay = settings.task_backoff_seconds * (2 ** max(0, task.attempts - 1))
            task.available_at = utcnow() + timedelta(seconds=delay)
            task.locked_at = None
            task.locked_by = None
        db.commit()
        _update_run_stats(db, task, {"error": str(exc)}, success=False)
        return None


def _update_run_stats(db: Session, task: DiscoveryTask, stats: dict, *, success: bool) -> None:
    run = db.get(DiscoveryRun, task.run_id)
    if not run:
        return
    # Copy: JSON columns do not track in-place mutation, so a reassignment of
    # the same dict object would never be flushed.
    payload = dict(run.stats or {})
    payload["by_stage"] = {k: dict(v) for k, v in (payload.get("by_stage") or {}).items()}
    stage_stats = payload["by_stage"].setdefault(task.stage, {})
    stage_stats["tasks"] = stage_stats.get("tasks", 0) + 1
    if success:
        stage_stats["completed"] = stage_stats.get("completed", 0) + 1
        for key, value in (stats or {}).items():
            if isinstance(value, (int, float)):
                stage_stats[key] = stage_stats.get(key, 0) + value
        payload["tasks_completed"] = payload.get("tasks_completed", 0) + 1
    else:
        stage_stats["failed"] = stage_stats.get("failed", 0) + 1
        payload["tasks_failed"] = payload.get("tasks_failed", 0) + 1
        payload.setdefault("errors", []).append(
            {
                "stage": task.stage,
                "company_id": str(task.company_id) if task.company_id else None,
                "error": stats.get("error", "")[:500],
            }
        )
    payload["tasks_total"] = payload.get("tasks_total", 0) + 1
    run.stage = task.stage
    run.stats = payload
    db.commit()
    check_run_completion(db, run.id)


def check_run_completion(db: Session, run_id) -> bool:
    run = db.get(DiscoveryRun, run_id)
    if not run or run.status in {"completed", "failed", "cancelled"}:
        return run is not None
    pending = db.scalar(
        select(func.count(DiscoveryTask.id)).where(
            DiscoveryTask.run_id == run_id, DiscoveryTask.status.in_(["pending", "running"])
        )
    )
    if pending:
        return False
    failed = db.scalar(
        select(func.count(DiscoveryTask.id)).where(
            DiscoveryTask.run_id == run_id, DiscoveryTask.status == "failed"
        )
    )
    run.finished_at = utcnow()
    if run.cancel_requested:
        run.status = "cancelled"
    elif failed and not (run.stats or {}).get("tasks_completed"):
        run.status = "failed"
        run.error = f"{failed} task(s) failed"
    else:
        run.status = "completed"
        # Keep the last executed stage; "done" is a status, not a stage.
    db.commit()
    return True


def process_next(db: Session, worker_id: str) -> bool:
    """Claim and run one task. Returns False when the queue is empty."""
    task = claim_task(db, worker_id)
    if task is None:
        return False
    execute_task(db, task)
    return True


def execute_run_sync(db: Session, run_id, max_tasks: int = 500) -> DiscoveryRun:
    """Drain a run in the current process (used by CLI and the POC harness)."""
    import uuid as _uuid

    if not isinstance(run_id, _uuid.UUID):
        run_id = _uuid.UUID(str(run_id))
    run = db.get(DiscoveryRun, run_id)
    if run is None:
        raise ValueError("run not found")
    if run.status == "pending":
        run.status = "running"
        run.started_at = utcnow()
        db.commit()
    processed = 0
    waited = 0.0
    while processed < max_tasks:
        task = claim_task(db, worker_id=f"sync-{uuid.uuid4().hex[:6]}", run_id=run_id)
        if task is None:
            # A failed task waits for its backoff before retrying; in a sync
            # drain we honour that wait (bounded) instead of exiting early.
            pending = db.scalar(
                select(func.count(DiscoveryTask.id)).where(
                    DiscoveryTask.run_id == run_id,
                    DiscoveryTask.status.in_(["pending", "running"]),
                )
            )
            if pending and waited < 180.0:
                earliest = db.scalar(
                    select(func.min(DiscoveryTask.available_at)).where(
                        DiscoveryTask.run_id == run_id,
                        DiscoveryTask.status == "pending",
                    )
                )
                delay = 1.0
                if earliest is not None:
                    now = utcnow()
                    if earliest.tzinfo is None:
                        earliest = earliest.replace(tzinfo=UTC)
                    delay = max(0.2, min(10.0, (earliest - now).total_seconds()))
                time.sleep(delay)
                waited += delay
                continue
            break
        if task.run_id != run_id:
            # Another run's task: put it back untouched.
            task.status = "pending"
            task.locked_at = None
            task.locked_by = None
            db.commit()
            break
        execute_task(db, task)
        processed += 1
    check_run_completion(db, run_id)
    db.refresh(run)
    return run
