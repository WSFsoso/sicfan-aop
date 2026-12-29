from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

RESERVED_TOOL_PREFIXES = (
    "roles.",
    "role.",
    "devices.",
    "device.",
    "aop.",
    "admin.",
)


class RolePolicyError(ValueError):
    pass


class RoleToolPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    files: Literal["none", "read", "write"] = "none"
    terminal: bool = False
    allow_subagent: bool = False
    allowed_tools: list[str] = Field(default_factory=list, max_length=100)
    denied_tools: list[str] = Field(default_factory=list, max_length=100)
    max_terminal_tasks_per_hour: int = Field(default=20, ge=1, le=1000)
    allow_role_creation: Literal[False] = False
    allow_device_management: Literal[False] = False
    allow_pairing: Literal[False] = False

    @field_validator("allowed_tools", "denied_tools")
    @classmethod
    def validate_tool_names(cls, values: list[str]) -> list[str]:
        for value in values:
            if not value or len(value) > 100:
                raise ValueError("Tool names must be 1-100 characters")
            if value.startswith(RESERVED_TOOL_PREFIXES):
                raise ValueError(f"Tool {value} is reserved and cannot be granted to roles")
        return values

    @model_validator(mode="after")
    def validate_terminal_requires_write(self) -> "RoleToolPolicy":
        # A shell can read and modify any file the workspace can reach, so the
        # file-tool scope (`files`) cannot be narrower than what `terminal`
        # actually grants.  Refuse the unsafe combination at the policy layer
        # instead of emitting a warning and hoping the operator notices.
        if self.terminal and self.files != "write":
            raise ValueError(
                "terminal=true requires files=write: a shell can read and modify files outside the file scope"
            )
        return self


def default_policy() -> dict:
    return RoleToolPolicy().model_dump()


def normalize_policy(policy: dict | None) -> dict:
    if not policy:
        return default_policy()
    try:
        return RoleToolPolicy.model_validate(policy).model_dump()
    except Exception as exc:
        raise RolePolicyError(str(exc)) from exc


def policy_hash(policy: dict) -> str:
    normalized = normalize_policy(policy)
    canonical = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def activation_preview(role) -> dict:
    policy = normalize_policy(role.policy)
    warnings: list[str] = []
    if policy["files"] == "write":
        warnings.append("角色可修改授权 workspace 文件")
    elif policy["files"] == "read":
        warnings.append("角色可读取授权 workspace 文件")
    if policy["terminal"]:
        warnings.append("角色可向已授权终端派发 dsh.run 任务")
        warnings.append("终端权限与 files=write 绑定：shell 可读写 workspace 全部文件")
    if policy["allow_subagent"]:
        warnings.append("角色可启用 DSH subagent")
    if not policy["terminal"]:
        warnings.append("终端权限关闭：角色不能派发终端任务")
    warnings.append("角色不能创建角色、登记设备或生成终端绑定码")
    return {
        "policy": policy,
        "policy_hash": policy_hash(policy),
        "warnings": warnings,
        "permissions": {
            "files": policy["files"],
            "terminal": policy["terminal"],
            "subagent": policy["allow_subagent"],
            "allowed_tools": policy["allowed_tools"],
            "model": "部署默认模型",
            "role_creation": False,
            "device_management": False,
            "pairing": False,
        },
    }


def terminal_allowed(policy: dict | None) -> bool:
    try:
        return normalize_policy(policy)["terminal"]
    except RolePolicyError:
        # Legacy roles that still carry terminal=true with a narrower file
        # scope are treated as terminal-disabled until the policy is updated.
        return False
