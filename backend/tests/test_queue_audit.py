from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.models import DiscoveryRun, DiscoveryTask
from app.pipeline.runner import claim_task, reclaim_stale_tasks


def _run(db) -> DiscoveryRun:
    run = DiscoveryRun(status="pending", stage="discover_companies", triggered_by="test")
    db.add(run)
    db.flush()
    return run


def _task(db, run, key: str, **kwargs) -> DiscoveryTask:
    kwargs.setdefault("status", "pending")
    task = DiscoveryTask(
        run_id=run.id,
        stage="discover_companies",
        task_type="discover_companies",
        idempotency_key=key,
        **kwargs,
    )
    db.add(task)
    db.flush()
    return task


def test_claim_task_can_be_scoped_to_one_run(db) -> None:
    run_a = _run(db)
    run_b = _run(db)
    _task(db, run_b, "b:root")  # older, would be claimed first without a scope
    task_a = _task(db, run_a, "a:root")
    db.commit()
    claimed = claim_task(db, "worker", run_id=run_a.id)
    assert claimed is not None and claimed.id == task_a.id
    remaining = db.query(DiscoveryTask).filter_by(run_id=run_b.id).one()
    assert remaining.status == "pending"
    assert remaining.attempts == 0


def test_reclaim_failed_task_finalizes_its_run(db) -> None:
    run = _run(db)
    run.status = "running"
    task = _task(
        db,
        run,
        "run:root",
        status="running",
        attempts=3,
        max_attempts=3,
        locked_at=datetime.now(UTC) - timedelta(hours=1),
    )
    db.commit()
    reclaim_stale_tasks(db)
    db.refresh(task)
    db.refresh(run)
    assert task.status == "failed"
    assert run.status == "failed"
    assert run.finished_at is not None
