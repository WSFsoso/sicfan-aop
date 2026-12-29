"""In-process sliding-window rate limiting for sensitive endpoints.

State is kept in process memory; the single-node deployment runs one uvicorn
process for the hub and one in-process gateway, so this is sufficient.  A
restart resets the counters, which is acceptable for brute-force throttling.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Callable

from hub.config import Settings

_MAX_KEYS = 50_000


class RequestLimiter:
    """Counts every hit inside a sliding window (request-rate limit)."""

    def __init__(self, limit: int, window_seconds: float, clock: Callable[[], float] = time.monotonic):
        self.limit = max(1, int(limit))
        self.window = max(1.0, float(window_seconds))
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        hits = self._hits.setdefault(key, deque())
        cutoff = now - self.window
        while hits and hits[0] <= cutoff:
            hits.popleft()
        return hits

    def check(self, key: str) -> tuple[bool, int]:
        """Record a hit and return ``(allowed, retry_after_seconds)``."""
        now = self._clock()
        with self._lock:
            if len(self._hits) > _MAX_KEYS:
                self._hits.clear()
            hits = self._prune(key, now)
            if len(hits) >= self.limit:
                retry = max(1, int(math.ceil(hits[0] + self.window - now)))
                return False, retry
            hits.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


class FailureLimiter:
    """Counts failures only (password brute-force style limits).

    Callers check :meth:`blocked_for` before attempting and call :meth:`record`
    after a failure; :meth:`clear` drops a key after a successful attempt.
    """

    def __init__(self, limit: int, window_seconds: float, clock: Callable[[], float] = time.monotonic):
        self.limit = max(1, int(limit))
        self.window = max(1.0, float(window_seconds))
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        hits = self._hits.get(key)
        if hits is None:
            return deque()
        cutoff = now - self.window
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if not hits:
            self._hits.pop(key, None)
        return hits

    def blocked_for(self, key: str) -> int:
        """Seconds remaining before another attempt is allowed (0 = allowed)."""
        now = self._clock()
        with self._lock:
            hits = self._prune(key, now)
            if len(hits) < self.limit:
                return 0
            return max(1, int(math.ceil(hits[0] + self.window - now)))

    def record(self, key: str) -> None:
        now = self._clock()
        with self._lock:
            if len(self._hits) > _MAX_KEYS:
                self._hits.clear()
            hits = self._hits.setdefault(key, deque())
            cutoff = now - self.window
            while hits and hits[0] <= cutoff:
                hits.popleft()
            hits.append(now)

    def clear(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


_login_failures: FailureLimiter | None = None
_login_ip_failures: FailureLimiter | None = None
_forgot_requests: RequestLimiter | None = None
_launch_requests: RequestLimiter | None = None


def _ensure(settings: Settings) -> None:
    global _login_failures, _login_ip_failures, _forgot_requests, _launch_requests
    if _login_failures is None:
        window = float(settings.login_failure_window_seconds)
        _login_failures = FailureLimiter(settings.login_max_failures, window)
        _login_ip_failures = FailureLimiter(settings.login_ip_max_failures, window)
    if _forgot_requests is None:
        _forgot_requests = RequestLimiter(
            settings.forgot_max_requests, settings.forgot_window_seconds
        )
    if _launch_requests is None:
        _launch_requests = RequestLimiter(
            settings.launch_max_requests, settings.launch_window_seconds
        )


def reset_rate_limiters() -> None:
    """Drop all counters and recreate limiters from the current settings."""
    global _login_failures, _login_ip_failures, _forgot_requests, _launch_requests
    _login_failures = None
    _login_ip_failures = None
    _forgot_requests = None
    _launch_requests = None


def _user_key(username: str) -> str:
    return f"user:{username.strip().lower()}"


def _ip_key(ip: str) -> str:
    return f"ip:{ip}"


def login_blocked_seconds(settings: Settings, username: str, ip: str) -> int:
    if not settings.rate_limit_enabled:
        return 0
    _ensure(settings)
    assert _login_failures is not None and _login_ip_failures is not None
    user_wait = _login_failures.blocked_for(_user_key(username))
    ip_wait = _login_ip_failures.blocked_for(_ip_key(ip))
    return max(user_wait, ip_wait)


def record_login_failure(settings: Settings, username: str, ip: str) -> None:
    _ensure(settings)
    assert _login_failures is not None and _login_ip_failures is not None
    _login_failures.record(_user_key(username))
    _login_ip_failures.record(_ip_key(ip))


def clear_login_failures(settings: Settings, username: str) -> None:
    _ensure(settings)
    assert _login_failures is not None
    _login_failures.clear(_user_key(username))


def allow_forgot_request(settings: Settings, ip: str) -> tuple[bool, int]:
    if not settings.rate_limit_enabled:
        return True, 0
    _ensure(settings)
    assert _forgot_requests is not None
    return _forgot_requests.check(_ip_key(ip))


def allow_launch_request(settings: Settings, ip: str) -> tuple[bool, int]:
    if not settings.rate_limit_enabled:
        return True, 0
    _ensure(settings)
    assert _launch_requests is not None
    return _launch_requests.check(_ip_key(ip))
