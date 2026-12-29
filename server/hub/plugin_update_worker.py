"""Background worker for link-installed third-party plugin auto-updates.

Wakes periodically and lets ``hub.plugins_admin.process_due_plugin_updates``
check plugins whose ``auto_update`` flag is enabled and whose last check is
older than ``plugin_update_check_seconds``.
"""
from __future__ import annotations

import threading

from hub.config import get_settings
from hub.observability import log_event
from hub.plugins_admin import process_due_plugin_updates

_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop() -> None:
    while True:
        try:
            process_due_plugin_updates()
        except Exception as exc:  # noqa: BLE001 - worker must stay alive and report
            log_event(
                "plugin.update.worker_error",
                error=f"{type(exc).__name__}: {exc}"[:200],
            )
        interval = max(30, int(get_settings().plugin_update_check_seconds))
        # Wake at least once a minute so newly enabled plugins and short test
        # intervals are picked up without waiting the full production period.
        if _stop.wait(min(interval, 60)):
            return


def start_plugin_update_worker() -> None:
    global _thread
    if not get_settings().plugin_update_check_enabled:
        return
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="aop-plugin-updates", daemon=True)
    _thread.start()


def stop_plugin_update_worker() -> None:
    global _thread
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=2)
        _thread = None
