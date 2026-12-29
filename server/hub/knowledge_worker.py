import threading
import time

from hub.config import get_settings
from hub.database import SessionLocal
from hub.knowledge import process_pending_documents
from hub.observability import log_event


def _loop() -> None:
    while True:
        try:
            settings = get_settings()
            with SessionLocal() as db:
                process_pending_documents(db, settings)
        except Exception as exc:  # noqa: BLE001 - worker must stay alive and report
            log_event(
                "knowledge.worker_error",
                error=f"{type(exc).__name__}: {exc}"[:200],
            )
        time.sleep(max(1, get_settings().knowledge_worker_seconds))


def start_knowledge_worker() -> None:
    """Start the background ingestion worker only when async ingestion is enabled."""
    if not get_settings().knowledge_async_ingest:
        return
    thread = threading.Thread(target=_loop, name="aop-knowledge-worker", daemon=True)
    thread.start()
