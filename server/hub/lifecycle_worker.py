import threading
import time

from hub.config import get_settings
from hub.database import SessionLocal
from hub.exports import expire_stale_exports
from hub.lifecycle import purge_due
from hub.observability import log_event


def _loop() -> None:
    while True:
        try:
            settings = get_settings()
            with SessionLocal() as db:
                purge_due(db, settings)
                expire_stale_exports(db, settings)
        except Exception as exc:  # noqa: BLE001 - worker must stay alive and report
            log_event(
                "lifecycle.worker_error",
                error=f"{type(exc).__name__}: {exc}"[:200],
            )
        time.sleep(max(5, get_settings().lifecycle_worker_seconds))


def start_lifecycle_worker() -> None:
    if not get_settings().lifecycle_worker_enabled:
        return
    thread = threading.Thread(target=_loop, name="aop-lifecycle-worker", daemon=True)
    thread.start()
