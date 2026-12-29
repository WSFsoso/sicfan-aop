import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from hub.cards import safe_task_card
from hub.config import get_settings
from hub.database import SessionLocal
from hub.models import Task


def expire_stale_tasks(db, timeout_seconds: int, now: datetime | None = None) -> int:
    """Mark queued/running tasks older than the configured timeout as failed.

    The conditional UPDATE is safe under concurrent workers: only rows still in
    a non-terminal state are changed.
    """
    current = now or datetime.now(timezone.utc)
    cutoff = current - timedelta(seconds=max(1, timeout_seconds))
    stale_ids = list(
        db.scalars(
            select(Task.id)
            .where(Task.status.in_(("queued", "running")), Task.created_at < cutoff)
            .limit(500)
        ).all()
    )
    result = db.execute(
        update(Task)
        .where(Task.status.in_(("queued", "running")), Task.created_at < cutoff)
        .values(
            status="failed",
            error="Task timed out",
            completed_at=current,
            updated_at=current,
        )
        .execution_options(synchronize_session=False)
    )
    db.commit()
    count = result.rowcount or 0
    if count:
        for task_id in stale_ids:
            safe_task_card(db, task_id, "failed")
    return count


def _loop() -> None:
    while True:
        settings = get_settings()
        try:
            with SessionLocal() as db:
                expire_stale_tasks(db, settings.task_timeout_seconds)
        except Exception:
            pass
        time.sleep(max(1, settings.task_sweeper_seconds))


def start_task_timeout_worker() -> None:
    if get_settings().task_timeout_seconds <= 0:
        return
    thread = threading.Thread(target=_loop, name="aop-task-timeout", daemon=True)
    thread.start()
