from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.models import DiscoveryRun, DiscoveryTask
from app.pipeline.runner import claim_task, enqueue_task


def _run(db: Session) -> DiscoveryRun:
    run = DiscoveryRun(triggered_by="test")
    db.add(run)
    db.flush()
    return run


def test_enqueue_with_the_same_idempotency_key_creates_one_task(db: Session) -> None:
    run = _run(db)
    company_id = uuid.uuid4()
    first = enqueue_task(db, run_id=run.id, stage="fetch_site", company_id=company_id)
    second = enqueue_task(db, run_id=run.id, stage="fetch_site", company_id=company_id)
    db.commit()

    assert first is not None
    assert second is not None
    assert first.id == second.id
    assert db.query(DiscoveryTask).count() == 1


def test_enqueue_returns_existing_task_after_retry(db: Session) -> None:
    run = _run(db)
    key = f"{run.id}:fetch_site:{uuid.uuid4()}"
    enqueue_task(db, run_id=run.id, stage="fetch_site", idempotency_key=key)
    db.commit()
    # A resumed worker re-running the same unit of work must not duplicate it.
    again = enqueue_task(db, run_id=run.id, stage="fetch_site", idempotency_key=key)
    db.commit()
    assert again is not None
    assert db.query(DiscoveryTask).filter(DiscoveryTask.idempotency_key == key).count() == 1


def test_claim_task_marks_the_task_running_and_increments_attempts(db: Session) -> None:
    run = _run(db)
    task = enqueue_task(db, run_id=run.id, stage="fetch_site", idempotency_key="k1")
    db.commit()

    claimed = claim_task(db, worker_id="test-worker")
    assert claimed is not None
    assert claimed.id == task.id
    assert claimed.status == "running"
    assert claimed.attempts == 1
    assert claimed.locked_by == "test-worker"

    # A second worker gets nothing while the task is in flight.
    assert claim_task(db, worker_id="test-worker-2") is None
