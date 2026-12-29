from __future__ import annotations

import threading

from hub.config import get_settings
from hub.supervisor import get_supervisor

_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop() -> None:
    while True:
        try:
            get_supervisor().tick()
        except Exception:
            pass
        if _stop.wait(max(2, int(get_settings().dsh_supervisor_seconds))):
            return


def start_supervisor_worker() -> None:
    global _thread
    settings = get_settings()
    if not settings.dsh_supervisor_enabled:
        return
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="aop-dsh-supervisor", daemon=True)
    _thread.start()


def stop_supervisor_worker() -> None:
    global _thread
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=2)
        _thread = None
