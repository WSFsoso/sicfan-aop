"""In-process Prometheus-style metrics for the hub and DSH gateway.

The hub and the in-process DSH gateway share one Python process, so counters
live in module memory and are exposed as Prometheus text format on ``/metrics``
(disabled unless ``HUB_METRICS_TOKEN`` is set; only protected by a bearer
token and normally scraped from loopback).
"""

from __future__ import annotations

import threading
from collections import Counter

_lock = threading.Lock()
_http_requests: Counter[tuple[str, str, int]] = Counter()
_rate_limits: Counter[str] = Counter()
_http_duration_sum = 0.0
_http_duration_count = 0


def observe_request(service: str, method: str, status: int, duration_seconds: float) -> None:
    global _http_duration_sum, _http_duration_count
    with _lock:
        _http_requests[(service, method, status)] += 1
        _http_duration_sum += duration_seconds
        _http_duration_count += 1


def observe_rate_limit(scope: str) -> None:
    with _lock:
        _rate_limits[scope] += 1


def reset_metrics() -> None:
    global _http_duration_sum, _http_duration_count
    with _lock:
        _http_requests.clear()
        _rate_limits.clear()
        _http_duration_sum = 0.0
        _http_duration_count = 0


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _gauge(name: str, help_text: str, series: dict[str, int]) -> list[str]:
    lines = [f"# HELP {name} {help_text}", f"# TYPE {name} gauge"]
    for label_value, value in sorted(series.items()):
        lines.append(f'{name}{{status="{_escape(label_value)}"}} {int(value)}')
    return lines


def render_prometheus(extra_lines: list[str] | None = None) -> str:
    with _lock:
        requests = sorted(_http_requests.items())
        rate_limits = sorted(_rate_limits.items())
        duration_sum = _http_duration_sum
        duration_count = _http_duration_count
    lines = [
        "# HELP aop_http_requests_total HTTP requests handled by AOP processes.",
        "# TYPE aop_http_requests_total counter",
    ]
    for (service, method, status), count in requests:
        lines.append(
            "aop_http_requests_total"
            f'{{service="{_escape(service)}",method="{_escape(method)}",status="{status}"}} {count}'
        )
    lines += [
        "# HELP aop_http_request_duration_seconds HTTP request duration summary in seconds.",
        "# TYPE aop_http_request_duration_seconds summary",
        f"aop_http_request_duration_seconds_sum {duration_sum:.6f}",
        f"aop_http_request_duration_seconds_count {duration_count}",
        "# HELP aop_rate_limit_rejections_total Requests rejected with HTTP 429 by scope.",
        "# TYPE aop_rate_limit_rejections_total counter",
    ]
    for scope, count in rate_limits:
        lines.append(
            f'aop_rate_limit_rejections_total{{scope="{_escape(scope)}"}} {count}'
        )
    if extra_lines:
        lines.extend(extra_lines)
    return "\n".join(lines) + "\n"


def gauge_lines(name: str, help_text: str, series: dict[str, int]) -> list[str]:
    """Helper for DB-backed gauges appended by the /metrics route."""
    return _gauge(name, help_text, series)
