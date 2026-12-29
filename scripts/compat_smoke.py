#!/usr/bin/env python3
"""Real-process compatibility smoke test for the DSH runtime matrix.

Starts the installed DSH ``web`` profile on a loopback port with a throwaway
DSH_HOME / workspace and verifies the five contract points SicFAN relies on:

1. ``dsh --version`` matches the expected version (optional ``--dsh``).
2. stdout prints ``dsh web: <url>?token=...`` within the timeout.
3. ``GET /?token=...`` answers with a redirect and a ``dsh-auth-*`` cookie
   carrying ``HttpOnly`` + ``SameSite=Strict``.
4. The authenticated root page answers 200; the unauthenticated root is rejected.
5. The WebSocket endpoint ``/api/remote.mux`` accepts the upgrade.

It never calls a model API. Exits non-zero on the first failed check and prints
a JSON summary when ``--json`` is given.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
READY_RE = re.compile(r"dsh web:\s+(https?://\S+)")
INHERITED_ENV = (
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "OS",
)


class SmokeFailure(RuntimeError):
    pass


def _first_file(*candidates: str | os.PathLike[str] | None) -> str | None:
    for candidate in candidates:
        if candidate and Path(candidate).expanduser().is_file():
            return str(Path(candidate).expanduser())
    return None


def resolve_node(explicit: str | None) -> str:
    runtime_root = ROOT / ".runtime"
    local = sorted(runtime_root.glob("node-*/node.exe")) + sorted(
        runtime_root.glob("node-*/bin/node")
    )
    found = _first_file(
        explicit,
        os.environ.get("HUB_DSH_NODE_BIN"),
        *(str(path) for path in local),
        shutil.which("node"),
    )
    if not found:
        raise SmokeFailure("找不到 Node.js（可用 --node 指定，或设置 HUB_DSH_NODE_BIN）")
    return found


def resolve_entry(explicit: str | None) -> str:
    local = ROOT / ".runtime" / "dsh" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
    found = _first_file(explicit, os.environ.get("HUB_DSH_ENTRY_BIN"), str(local))
    if found:
        return found
    shim = shutil.which("dsh")
    if shim:
        resolved = Path(shim).resolve()
        candidates: list[Path] = []
        if resolved.name == "bin.js":
            candidates.append(resolved)
        parent = Path(shim).parent
        candidates.extend(
            [
                parent / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js",
                parent / "lib" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js",
            ]
        )
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
    raise SmokeFailure("找不到 DSH 入口 bin.js（可用 --entry 指定，或设置 HUB_DSH_ENTRY_BIN）")


def _free_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])
    finally:
        probe.close()


def _run_version(command: list[str]) -> str:
    env = os.environ.copy()
    env.pop("NODE_OPTIONS", None)
    proc = subprocess.run(command, capture_output=True, text=True, timeout=30, env=env)
    if proc.returncode != 0:
        raise SmokeFailure(
            f"版本命令失败 {' '.join(command[:2])}: {(proc.stderr or proc.stdout or '').strip()[:300]}"
        )
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    if not lines:
        raise SmokeFailure(f"版本命令无输出: {' '.join(command[:2])}")
    return lines[-1].split()[-1].lstrip("v")


def _child_env(node_bin: str, home: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for key in INHERITED_ENV:
        value = os.environ.get(key)
        if value:
            env[key] = value
    env.update(
        {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "DSH_HOME": str(home),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_DATA_HOME": str(home / ".local" / "share"),
            "XDG_STATE_HOME": str(home / ".local" / "state"),
            "NO_COLOR": "1",
            "DO_NOT_TRACK": "1",
        }
    )
    parent = os.environ.get("PATH") or os.environ.get("Path") or ""
    node_dir = str(Path(node_bin).parent)
    env["PATH"] = f"{node_dir}{os.pathsep}{parent}" if parent else node_dir
    return env


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def _fetch(url: str, headers: dict[str, str] | None = None, *, follow: bool = False):
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with opener.open(request, timeout=15) as response:
            return response.status, response.headers, response.read(65536)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read(65536) or b""


async def _websocket_ok(port: int, cookie: str) -> bool:
    try:
        import websockets
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise SmokeFailure("需要 websockets 才能检查 /api/remote.mux（pip install websockets）") from exc
    url = f"ws://127.0.0.1:{port}/api/remote.mux"
    headers = {"Cookie": cookie, "Origin": f"http://127.0.0.1:{port}"}
    try:
        connector = websockets.connect(url, additional_headers=headers, open_timeout=10, close_timeout=2)
    except TypeError:
        connector = websockets.connect(url, extra_headers=headers, open_timeout=10, close_timeout=2)
    async with connector:
        return True


def run(args: argparse.Namespace) -> dict:
    node_bin = resolve_node(args.node)
    entry = resolve_entry(args.entry)
    node_version = _run_version([node_bin, "--version"])
    dsh_version = _run_version([node_bin, entry, "--version"])
    if args.dsh and dsh_version != args.dsh.strip():
        raise SmokeFailure(f"DSH 版本不符：期望 {args.dsh}，实际 {dsh_version}")

    port = _free_port()
    home = Path(tempfile.mkdtemp(prefix="aop-compat-home-"))
    workspace = Path(tempfile.mkdtemp(prefix="aop-compat-workspace-"))
    public_url = f"http://127.0.0.1:{port}/"
    command = [
        node_bin,
        entry,
        "web",
        "--no-open",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--public-url",
        public_url,
        "--trusted-host",
        "127.0.0.1",
    ]
    proc = subprocess.Popen(
        command,
        cwd=str(workspace),
        env=_child_env(node_bin, home),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    lines: list[str] = []

    def _pump() -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            events.put(raw.rstrip("\r\n"))
        events.put(None)

    events: "queue.Queue[str | None]" = queue.Queue()
    threading.Thread(target=_pump, daemon=True).start()
    token_url: str | None = None
    checks: dict[str, bool] = {
        "version": True,
        "ready_line": False,
        "token_exchange": False,
        "authenticated_root": False,
        "unauthenticated_rejected": False,
        "websocket": False,
    }
    try:
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            try:
                line = events.get(timeout=min(1.0, max(0.05, deadline - time.monotonic())))
            except queue.Empty:
                if proc.poll() is not None:
                    break
                continue
            if line is None:
                break
            lines.append(line)
            if args.verbose:
                print(f"[dsh] {line}", file=sys.stderr, flush=True)
            match = READY_RE.search(line)
            if match:
                token_url = match.group(1)
                break
        if token_url is None:
            tail = " | ".join(lines[-8:])
            raise SmokeFailure(
                f"DSH 未在 {args.timeout:.0f}s 内报告启动地址（exit={proc.poll()}）: {tail}"
            )
        checks["ready_line"] = True
        parsed = urllib.parse.urlsplit(token_url)
        if parsed.hostname not in {"127.0.0.1", "localhost"}:
            raise SmokeFailure(f"启动地址不是回环地址: {token_url}")

        status, headers, _ = _fetch(token_url)
        cookie_header = headers.get("Set-Cookie", "") if headers is not None else ""
        if status not in (301, 302, 303, 307, 308):
            raise SmokeFailure(f"token 交换未重定向: HTTP {status}")
        lowered = cookie_header.lower()
        if "dsh-auth-" not in lowered or "httponly" not in lowered or "samesite=strict" not in lowered:
            raise SmokeFailure(f"token 交换未返回预期的 dsh-auth Cookie: {cookie_header[:160]}")
        checks["token_exchange"] = True
        cookie = cookie_header.split(";", 1)[0]

        status, headers, body = _fetch(public_url, headers={"Cookie": cookie})
        content_type = (headers.get("Content-Type", "") if headers is not None else "").lower()
        if status != 200 or "html" not in content_type or len(body) < 512:
            raise SmokeFailure(f"认证后根页面异常: HTTP {status} {content_type} {len(body)} bytes")
        checks["authenticated_root"] = True

        status, _, _ = _fetch(public_url)
        if status not in (401, 403):
            raise SmokeFailure(f"未认证根页面未拒绝: HTTP {status}")
        checks["unauthenticated_rejected"] = True

        if not asyncio.run(_websocket_ok(port, cookie)):
            raise SmokeFailure("WebSocket /api/remote.mux 未完成升级")
        checks["websocket"] = True
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(workspace, ignore_errors=True)

    return {
        "ok": True,
        "node_version": node_version,
        "dsh_version": dsh_version,
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="DSH 兼容矩阵真实进程冒烟")
    parser.add_argument("--node", help="Node 可执行文件路径")
    parser.add_argument("--entry", help="DSH 入口 bin.js 路径")
    parser.add_argument("--dsh", help="期望的 DSH 版本（精确匹配）")
    parser.add_argument("--timeout", type=float, default=180.0, help="等待启动地址的秒数")
    parser.add_argument("--json", action="store_true", help="输出 JSON 摘要")
    parser.add_argument("--verbose", action="store_true", help="打印 DSH 启动日志")
    args = parser.parse_args()

    try:
        summary = run(args)
    except SmokeFailure as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"COMPAT_SMOKE_FAILED: {exc}")
        return 1
    if args.json:
        print(json.dumps(summary, ensure_ascii=False))
    else:
        print(
            "COMPAT_SMOKE_OK "
            f"node={summary['node_version']} dsh={summary['dsh_version']} "
            f"checks={','.join(summary['checks'])}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
