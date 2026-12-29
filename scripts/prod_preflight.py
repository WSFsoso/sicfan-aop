#!/usr/bin/env python3
"""Pre-flight checks for an AOP production deployment behind a reverse proxy.

Run this after DNS points at the server and the proxy has certificates:

  python scripts/prod_preflight.py \
      --hub https://hub.example.com \
      --workspace alice.example.com --workspace bob.example.com \
      [--cacert /path/to/extra-ca.pem] [--resolve alice.example.com:203.0.113.10]

Checks (client side, no credentials required):
  * DNS resolution + TCP 80/443 reachability
  * TLS certificate chain against the system CA store (or --cacert), expiry, SAN
  * http:// -> https:// redirect
  * Hub /readyz JSON, HSTS, server banner
  * Workspace host: unauthenticated "/" must not expose the DSH app,
    /aop-launch?token=... must be 400, no launch token/ticket leak, HSTS present

Exit code 0 when every check passed, 1 when any FAIL exists.
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import socket
import ssl
import sys
from dataclasses import dataclass, field
from urllib.parse import urlsplit

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"


@dataclass
class Report:
    rows: list[tuple[str, str, str]] = field(default_factory=list)

    def add(self, status: str, name: str, detail: str = "") -> None:
        self.rows.append((status, name, detail))

    def dump(self) -> int:
        width = max(len(name) for _, name, _ in self.rows) if self.rows else 0
        for status, name, detail in self.rows:
            marker = {PASS: "ok  ", WARN: "warn", FAIL: "FAIL"}[status]
            print(f"[{marker}] {name.ljust(width)}  {detail}")
        failures = sum(1 for status, _, _ in self.rows if status == FAIL)
        warnings = sum(1 for status, _, _ in self.rows if status == WARN)
        print(f"\n{len(self.rows) - failures - warnings} passed, {warnings} warnings, {failures} failed")
        return 1 if failures else 0


def _connect(host: str, port: int, resolve: dict[str, str], timeout: float = 10.0) -> socket.socket:
    target = resolve.get(host, host)
    return socket.create_connection((target, port), timeout=timeout)


def _tls_context(cacert: str | None) -> ssl.SSLContext:
    context = ssl.create_default_context()
    if cacert:
        context.load_verify_locations(cafile=cacert)
    return context


def check_dns(report: Report, host: str, resolve: dict[str, str], port: int = 443) -> None:
    if host in resolve:
        report.add(PASS, f"dns {host}", f"overridden -> {resolve[host]}")
        return
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        report.add(FAIL, f"dns {host}", f"resolution failed: {exc}")
        return
    addresses = sorted({info[4][0] for info in infos})
    if not addresses:
        report.add(FAIL, f"dns {host}", "no addresses")
        return
    private = all(
        addr.startswith(("127.", "10.", "192.168.", "172.16.", "172.17.", "172.18.", "172.19.", "172.2", "172.3", "::1"))
        for addr in addresses
    )
    report.add(WARN if private else PASS, f"dns {host}", ", ".join(addresses) + (" (private/loopback)" if private else ""))


def check_tcp(report: Report, host: str, port: int, resolve: dict[str, str]) -> bool:
    try:
        with _connect(host, port, resolve):
            pass
    except OSError as exc:
        report.add(FAIL, f"tcp {host}:{port}", str(exc))
        return False
    report.add(PASS, f"tcp {host}:{port}", "connected")
    return True


def check_tls(
    report: Report, host: str, resolve: dict[str, str], context: ssl.SSLContext, min_days: int
) -> None:
    try:
        raw = _connect(host, 443, resolve)
    except OSError as exc:
        report.add(FAIL, f"tls {host}", f"connect failed: {exc}")
        return
    try:
        with context.wrap_socket(raw, server_hostname=host) as sock:
            cert = sock.getpeercert()
            version = sock.version()
    except ssl.SSLCertVerificationError as exc:
        report.add(FAIL, f"tls {host}", f"certificate verification failed: {exc.verify_message or exc}")
        return
    except OSError as exc:
        report.add(FAIL, f"tls {host}", f"handshake failed: {exc}")
        return
    finally:
        try:
            raw.close()
        except OSError:
            pass
    expires = dt.datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=dt.timezone.utc)
    days_left = (expires - dt.datetime.now(dt.timezone.utc)).days
    subject = ", ".join(f"{k}={v}" for pair in cert.get("subject", ()) for k, v in pair)
    sans = [value for kind, value in cert.get("subjectAltName", ()) if kind == "DNS"]
    detail = f"{version}, expires {expires.date()} ({days_left}d), SAN {', '.join(sans[:4])}"
    if days_left < min_days:
        report.add(FAIL, f"tls {host}", f"certificate expires within {min_days}d ({days_left}d left); {detail}")
    elif days_left < min_days + 16:
        report.add(WARN, f"tls {host}", f"certificate expires in {days_left} days; {detail}")
    else:
        report.add(PASS, f"tls {host}", detail)
    report.add(PASS, f"cert-subject {host}", subject or "(SAN-only certificate)")


def _https_request(
    host: str,
    path: str,
    resolve: dict[str, str],
    context: ssl.SSLContext,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> tuple[int, dict[str, str], bytes]:
    raw = _connect(host, 443, resolve, timeout=timeout)
    wrapped = context.wrap_socket(raw, server_hostname=host)
    conn = http.client.HTTPSConnection(host, 443, context=context, timeout=timeout)
    conn.sock = wrapped
    try:
        conn.request(method, path, headers=headers or {})
        response = conn.getresponse()
        body = response.read()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, body
    finally:
        conn.close()


def check_hub(report: Report, hub_host: str, resolve: dict[str, str], context: ssl.SSLContext) -> None:
    try:
        status, headers, body = _https_request(hub_host, "/readyz", resolve, context)
    except Exception as exc:  # noqa: BLE001
        report.add(FAIL, f"hub /readyz {hub_host}", str(exc))
        return
    detail = f"HTTP {status} {body[:80].decode(errors='replace')}"
    if status == 200:
        try:
            payload = json.loads(body)
            if payload.get("status") == "ready":
                report.add(PASS, f"hub /readyz {hub_host}", detail)
            else:
                report.add(FAIL, f"hub /readyz {hub_host}", detail)
        except ValueError:
            report.add(FAIL, f"hub /readyz {hub_host}", detail)
    else:
        report.add(FAIL, f"hub /readyz {hub_host}", detail)

    hsts = headers.get("strict-transport-security", "")
    report.add(PASS if "max-age=" in hsts else FAIL, f"hsts {hub_host}", hsts or "missing Strict-Transport-Security")
    server = headers.get("server", "")
    if server:
        report.add(WARN, f"server-header {hub_host}", f"Server: {server} (hide proxy version)")
    else:
        report.add(PASS, f"server-header {hub_host}", "hidden")

    try:
        status, _, _ = _https_request(hub_host, "/openapi.json", resolve, context)
        report.add(PASS if status == 200 else FAIL, f"hub /openapi.json {hub_host}", f"HTTP {status}")
    except Exception as exc:  # noqa: BLE001
        report.add(FAIL, f"hub /openapi.json {hub_host}", str(exc))


def check_http_redirect(report: Report, host: str, resolve: dict[str, str]) -> None:
    try:
        raw = _connect(host, 80, resolve)
    except OSError as exc:
        report.add(FAIL, f"http->https {host}", f"port 80 unreachable: {exc}")
        return
    try:
        conn = http.client.HTTPConnection(host, 80, timeout=10)
        conn.sock = raw
        conn.request("GET", "/readyz", headers={"Host": host})
        response = conn.getresponse()
        response.read()
        location = response.getheader("Location", "")
        status = response.status
        conn.close()
    except Exception as exc:  # noqa: BLE001
        report.add(FAIL, f"http->https {host}", str(exc))
        return
    if status in (301, 302, 307, 308) and location.startswith("https://"):
        report.add(PASS, f"http->https {host}", f"HTTP {status} -> {location}")
    else:
        report.add(FAIL, f"http->https {host}", f"HTTP {status} Location={location!r} (expected redirect to https://)")


def check_workspace(report: Report, host: str, resolve: dict[str, str], context: ssl.SSLContext) -> None:
    try:
        status, headers, body = _https_request(host, "/", resolve, context)
        text = body.decode(errors="replace")
    except Exception as exc:  # noqa: BLE001
        report.add(FAIL, f"workspace / {host}", str(exc))
        return
    leaked = "dsh_launch_" in text or "?token=" in text
    if leaked:
        report.add(FAIL, f"workspace / {host}", f"HTTP {status}: response leaks launch token/ticket")
    elif status == 200 and "DeepSeek Harness" in text:
        report.add(FAIL, f"workspace / {host}", f"HTTP {status}: unauthenticated access served DSH app")
    else:
        report.add(PASS, f"workspace / {host}", f"HTTP {status}, {len(body)} bytes, no token leak")

    hsts = headers.get("strict-transport-security", "")
    report.add(PASS if "max-age=" in hsts else FAIL, f"hsts {host}", hsts or "missing Strict-Transport-Security")

    try:
        status, headers, _ = _https_request(host, "/aop-launch?token=preflight-probe", resolve, context)
        report.add(PASS if status == 400 else FAIL, f"workspace ?token= {host}", f"HTTP {status} (expected 400)")
    except Exception as exc:  # noqa: BLE001
        report.add(FAIL, f"workspace ?token= {host}", str(exc))

    try:
        status, headers, body = _https_request(host, "/aop-launch", resolve, context)
        text = body.decode(errors="replace")
        if status in (400, 401, 403, 404) and "dsh_launch_" not in text:
            report.add(PASS, f"workspace /aop-launch {host}", f"HTTP {status} without ticket rejected")
        else:
            report.add(FAIL, f"workspace /aop-launch {host}", f"HTTP {status} (expected 4xx, no ticket issued)")
    except Exception as exc:  # noqa: BLE001
        report.add(FAIL, f"workspace /aop-launch {host}", str(exc))


def _hostname(value: str) -> str:
    parsed = urlsplit(value if "://" in value else f"https://{value}")
    if not parsed.hostname:
        raise argparse.ArgumentTypeError(f"invalid host: {value}")
    return parsed.hostname


def _resolve_pair(value: str) -> tuple[str, str]:
    if ":" not in value:
        raise argparse.ArgumentTypeError("expected HOST:IP")
    host, ip = value.rsplit(":", 1)
    return host, ip


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--hub", required=True, type=_hostname, help="hub host, e.g. hub.example.com or https://hub.example.com")
    parser.add_argument("--workspace", action="append", type=_hostname, default=[], help="workspace host (repeatable)")
    parser.add_argument("--cacert", default=None, help="extra CA bundle (e.g. internal CA); system CAs still trusted")
    parser.add_argument("--resolve", action="append", type=_resolve_pair, default=[], metavar="HOST:IP", help="override DNS for a host (repeatable)")
    parser.add_argument("--skip-http", action="store_true", help="skip the port-80 redirect check")
    parser.add_argument(
        "--min-cert-days",
        type=int,
        default=14,
        help="fail when a certificate expires within N days (default 14; use 0 for short-lived internal CAs)",
    )
    args = parser.parse_args()

    resolve = dict(args.resolve)
    context = _tls_context(args.cacert)
    report = Report()

    hosts = [args.hub, *args.workspace]
    for host in dict.fromkeys(hosts):
        check_dns(report, host, resolve)
        check_tcp(report, host, 443, resolve)
        check_tls(report, host, resolve, context, args.min_cert_days)
    if not args.skip_http:
        for host in dict.fromkeys(hosts):
            check_http_redirect(report, host, resolve)
    check_hub(report, args.hub, resolve, context)
    for host in args.workspace:
        check_workspace(report, host, resolve, context)
    return report.dump()


if __name__ == "__main__":
    sys.exit(main())
