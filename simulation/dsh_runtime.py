from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

RUNTIME_DIR = Path(__file__).resolve().parent.parent / ".runtime"
DEFAULT_NODE = RUNTIME_DIR / "node-v24.22.3-win-x64" / "node.exe"
DEFAULT_DSH = (
    RUNTIME_DIR
    / "dsh"
    / "node_modules"
    / "@deepseek-ai"
    / "dsh"
    / "lib"
    / "bin.js"
)
TOKEN_LINE = re.compile(r"dsh web:\s+(https?://\S+)")


class DshStartupError(RuntimeError):
    pass


@dataclass
class DshWebInstance:
    display_name: str
    slug: str
    host: str
    port: int
    home: Path
    workspace: Path
    log_path: Path
    process: subprocess.Popen | None = field(default=None, init=False)
    url: str | None = field(default=None, init=False)
    _ready: threading.Event = field(default_factory=threading.Event, init=False)
    _lines: list[str] = field(default_factory=list, init=False)

    @property
    def public_url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def _node(self) -> Path:
        override = os.environ.get("AOP_NODE_BIN")
        if override:
            return Path(override)
        if DEFAULT_NODE.is_file():
            return DEFAULT_NODE
        found = shutil.which("node")
        if found:
            result = subprocess.run([found, "--version"], capture_output=True, text=True)
            version = result.stdout.strip().lstrip("v")
            if version and tuple(int(part) for part in version.split(".")[:2]) >= (24, 9):
                return Path(found)
        raise DshStartupError(
            "Node.js 24.9+ is required for real DSH. Run simulation/setup_dsh_runtime.py "
            "or set AOP_NODE_BIN."
        )

    def _entry(self) -> Path:
        override = os.environ.get("AOP_DSH_BIN")
        if override:
            return Path(override)
        if DEFAULT_DSH.is_file():
            return DEFAULT_DSH
        raise DshStartupError(
            "DSH runtime is not installed. Run simulation/setup_dsh_runtime.py "
            "or set AOP_DSH_BIN."
        )

    def _read_output(self) -> None:
        assert self.process is not None
        assert self.process.stdout is not None
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("w", encoding="utf-8") as log:
            for raw_line in self.process.stdout:
                line = raw_line.rstrip()
                self._lines.append(line)
                if len(self._lines) > 80:
                    self._lines.pop(0)
                log.write(line + "\n")
                log.flush()
                match = TOKEN_LINE.search(line)
                if match and self.url is None:
                    self.url = match.group(1)
                    self._ready.set()

    def start(self, timeout: float = 90) -> str:
        node = self._node()
        entry = self._entry()
        self.home.mkdir(parents=True, exist_ok=True)
        self.workspace.mkdir(parents=True, exist_ok=True)
        # Keep the configured key/model, but force every instance onto its own home.
        env = os.environ.copy()
        env.update(
            {
                "HOME": str(self.home),
                "DSH_HOME": str(self.home),
                "XDG_CACHE_HOME": str(self.home / ".cache"),
                "NO_COLOR": "1",
                "PATH": f"{node.parent}{os.pathsep}{env.get('PATH', '')}",
            }
        )
        env.pop("SSH_CONNECTION", None)
        env.pop("SSH_TTY", None)
        # WorkBuddy injects a language shim through NODE_OPTIONS; DSH must start clean.
        env.pop("NODE_OPTIONS", None)
        command = [
            str(node),
            str(entry),
            "web",
            "--no-open",
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            "--public-url",
            self.public_url,
            "--trusted-host",
            self.host,
        ]
        self.process = subprocess.Popen(
            command,
            cwd=self.workspace,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        threading.Thread(target=self._read_output, name=f"dsh-log-{self.slug}", daemon=True).start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                tail = "\n".join(self._lines[-15:]) or "no output"
                raise DshStartupError(
                    f"DSH Web for {self.display_name} exited during startup.\n{tail}"
                )
            if self._ready.wait(0.5) and self.url:
                return self.url
        self.stop()
        tail = "\n".join(self._lines[-15:]) or "no output"
        raise DshStartupError(
            f"DSH Web for {self.display_name} did not print a startup URL within {timeout:.0f}s.\n{tail}"
        )

    def healthy(self) -> bool:
        if self.process is None or self.process.poll() is not None or not self.url:
            return False
        return True

    def stop(self) -> None:
        if self.process is None or self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)


def ensure_real_dsh_available() -> None:
    if not DEFAULT_NODE.is_file() and not os.environ.get("AOP_NODE_BIN"):
        raise DshStartupError(
            "Node.js 24 runtime is missing. Run simulation/setup_dsh_runtime.py first."
        )
    if not DEFAULT_DSH.is_file() and not os.environ.get("AOP_DSH_BIN"):
        raise DshStartupError(
            "DSH runtime is missing. Run simulation/setup_dsh_runtime.py first."
        )
