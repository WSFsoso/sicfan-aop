"""DSH upstream compatibility matrix: runtime probing and enforcement.

The single source of truth for supported versions is ``compat/dsh-matrix.json``
(override with ``HUB_DSH_MATRIX_PATH``). The supervisor probes the configured
Node binary and DSH entry before every managed start; a runtime outside the
matrix is refused unless ``HUB_DSH_COMPAT_ENFORCE=0`` is set as an emergency
escape hatch.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hub.paths import compat_matrix_path, project_root

ROOT = project_root()
DEFAULT_MATRIX_PATH = compat_matrix_path()
_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
_FALSY = {"0", "false", "no", "off"}


class DshCompatError(RuntimeError):
    """The installed DSH/Node runtime cannot be verified or is unsupported."""


@dataclass(frozen=True)
class DshRuntimeInfo:
    dsh_version: str
    node_version: str
    node_bin: str
    entry: str
    supported: bool
    reason: str | None = None


def parse_semver(value: str) -> tuple[int, int, int] | None:
    match = _SEMVER_RE.match(str(value).strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def matrix_path() -> Path:
    override = os.environ.get("HUB_DSH_MATRIX_PATH", "").strip()
    return Path(override).expanduser() if override else DEFAULT_MATRIX_PATH


def load_matrix(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else matrix_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DshCompatError(f"无法读取 DSH 兼容矩阵 {target}: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise DshCompatError(f"不支持的 DSH 兼容矩阵格式: {target}")
    return data


def supported_dsh_versions(matrix: dict[str, Any] | None = None) -> list[str]:
    data = matrix if matrix is not None else load_matrix()
    supported = data.get("dsh", {}).get("supported", [])
    if not isinstance(supported, list) or not all(isinstance(item, str) for item in supported):
        raise DshCompatError("DSH 兼容矩阵缺少 dsh.supported 列表")
    return [item.strip() for item in supported if item.strip()]


def minimum_node_version(matrix: dict[str, Any] | None = None) -> str:
    data = matrix if matrix is not None else load_matrix()
    value = data.get("node", {}).get("min")
    if not isinstance(value, str) or parse_semver(value) is None:
        raise DshCompatError("DSH 兼容矩阵缺少有效的 node.min")
    return value


def _version_output(command: list[str], *, timeout: float) -> str:
    env = os.environ.copy()
    env.pop("NODE_OPTIONS", None)
    try:
        proc = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, env=env
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DshCompatError(f"无法执行版本探测 {' '.join(command[:2])}: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        hint = detail[-1][:200] if detail else f"exit {proc.returncode}"
        raise DshCompatError(f"版本探测失败（{Path(command[0]).name}）: {hint}")
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    if not lines:
        raise DshCompatError(f"版本探测没有输出: {' '.join(command[:2])}")
    return lines[-1]


def probe_runtime(
    node_bin: str,
    entry: str,
    *,
    matrix: dict[str, Any] | None = None,
    timeout: float = 20.0,
) -> DshRuntimeInfo:
    data = matrix if matrix is not None else load_matrix()
    supported = supported_dsh_versions(data)
    node_min_text = minimum_node_version(data)
    node_min = parse_semver(node_min_text)
    assert node_min is not None

    node_raw = _version_output([node_bin, "--version"], timeout=timeout)
    dsh_raw = _version_output([node_bin, entry, "--version"], timeout=timeout)
    node_version = node_raw.split()[-1].lstrip("v")
    dsh_version = dsh_raw.split()[-1].lstrip("v")
    node_tuple = parse_semver(node_version)

    reasons: list[str] = []
    if dsh_version not in supported:
        reasons.append(f"DSH {dsh_version} 不在支持列表 {supported}")
    if node_tuple is None or node_tuple < node_min:
        reasons.append(f"Node {node_version} 低于最低要求 {node_min_text}")
    return DshRuntimeInfo(
        dsh_version=dsh_version,
        node_version=node_version,
        node_bin=node_bin,
        entry=entry,
        supported=not reasons,
        reason="；".join(reasons) or None,
    )


def enforcement_enabled() -> bool:
    return os.environ.get("HUB_DSH_COMPAT_ENFORCE", "1").strip().lower() not in _FALSY


def check_runtime(
    node_bin: str,
    entry: str,
    *,
    matrix: dict[str, Any] | None = None,
    timeout: float = 20.0,
) -> DshRuntimeInfo:
    info = probe_runtime(node_bin, entry, matrix=matrix, timeout=timeout)
    if not info.supported and enforcement_enabled():
        raise DshCompatError(
            f"不支持的 DSH 运行时：{info.reason}"
            f"（矩阵 {matrix_path()}；确需放行请设置 HUB_DSH_COMPAT_ENFORCE=0）"
        )
    return info
