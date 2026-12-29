from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from sqlalchemy import select

from hub.config import get_settings
from hub.database import SessionLocal
from hub.dsh_compat import (
    DshCompatError,
    DshRuntimeInfo,
    check_runtime,
    load_matrix,
    parse_semver,
    probe_runtime,
)
from hub.models import WorkspaceInstance
from hub.supervisor import DshSupervisor, DshSupervisorError

ROOT = Path(__file__).resolve().parents[2]


def test_matrix_is_well_formed():
    matrix = load_matrix(ROOT / "compat" / "dsh-matrix.json")
    assert matrix["schema"] == 1
    pinned = matrix["dsh"]["pinned"]
    supported = matrix["dsh"]["supported"]
    assert pinned in supported
    assert set(matrix["dsh"]["verified"]) <= set(supported)
    node_min = parse_semver(matrix["node"]["min"])
    node_verified = parse_semver(matrix["node"]["verified"])
    assert node_min is not None and node_verified is not None
    assert node_min <= node_verified


def test_packaging_files_match_matrix():
    matrix = load_matrix(ROOT / "compat" / "dsh-matrix.json")
    pinned = matrix["dsh"]["pinned"]
    node = matrix["node"]["verified"]

    dockerfile = (ROOT / "server" / "Dockerfile.dsh").read_text(encoding="utf-8")
    assert f"ARG NODE_VERSION={node}" in dockerfile
    assert f"ARG DSH_VERSION={pinned}" in dockerfile
    for relative in ("worker/Dockerfile", "worker/Dockerfile.web"):
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert f"@deepseek-ai/dsh@{pinned}" in text, relative

    lock = json.loads((ROOT / "plugins" / "plugin-lock.json").read_text(encoding="utf-8"))
    assert lock["verified_dsh_version"] == pinned


def _fake_versions(monkeypatch, *, node: str, dsh: str):
    def fake(command, *, timeout):
        return node if len(command) == 2 else dsh

    monkeypatch.setattr("hub.dsh_compat._version_output", fake)


def test_probe_runtime_accepts_matrix_versions(monkeypatch):
    _fake_versions(monkeypatch, node="v24.22.3", dsh="0.2.2-rc.3")
    info = probe_runtime("node", "bin.js")
    assert info.supported is True
    assert info.dsh_version == "0.2.2-rc.3"
    assert info.node_version == "24.22.3"


def test_probe_runtime_rejects_unknown_dsh(monkeypatch):
    _fake_versions(monkeypatch, node="v24.22.3", dsh="0.3.0")
    info = probe_runtime("node", "bin.js")
    assert info.supported is False
    assert info.reason and "0.3.0" in info.reason


def test_probe_runtime_rejects_old_node(monkeypatch):
    _fake_versions(monkeypatch, node="v24.8.0", dsh="0.2.2-rc.3")
    info = probe_runtime("node", "bin.js")
    assert info.supported is False
    assert info.reason and "Node 24.8.0" in info.reason


def test_check_runtime_raises_unless_disabled(monkeypatch):
    monkeypatch.setenv("HUB_DSH_COMPAT_ENFORCE", "1")
    monkeypatch.setattr(
        "hub.dsh_compat.probe_runtime",
        lambda *args, **kwargs: DshRuntimeInfo(
            dsh_version="0.3.0",
            node_version="24.22.3",
            node_bin="node",
            entry="bin.js",
            supported=False,
            reason="DSH 0.3.0 不在支持列表",
        ),
    )
    with pytest.raises(DshCompatError, match="不支持的 DSH 运行时"):
        check_runtime("node", "bin.js")

    monkeypatch.setenv("HUB_DSH_COMPAT_ENFORCE", "0")
    info = check_runtime("node", "bin.js")
    assert info.supported is False


def test_start_instance_rejects_unsupported_runtime(make_user, monkeypatch):
    member = make_user(username="member", role="member")
    with SessionLocal() as db:
        db.add(
            WorkspaceInstance(
                user_id=member.id,
                slug="member",
                public_url="http://member.localhost:3181/",
                host="member.localhost",
            )
        )
        db.commit()

    settings = get_settings().model_copy(
        update={
            "dsh_node_bin": sys.executable,
            "dsh_entry_bin": __file__,
            "dsh_supervisor_enabled": False,
        }
    )

    def refuse(node_bin, entry, **kwargs):
        raise DshCompatError("不支持的 DSH 运行时：DSH 9.9.9 不在支持列表")

    monkeypatch.setattr("hub.supervisor.check_runtime", refuse)
    supervisor = DshSupervisor(settings)
    try:
        with pytest.raises(DshSupervisorError, match="不支持的 DSH 运行时"):
            supervisor.start_instance(member.id, manual=True)
    finally:
        supervisor.shutdown()

    with SessionLocal() as db:
        instance = db.scalar(
            select(WorkspaceInstance).where(WorkspaceInstance.user_id == member.id)
        )
        assert instance is not None
        assert instance.status == "error"
        assert "不支持的 DSH 运行时" in (instance.last_error or "")


def test_snapshot_exposes_runtime_versions(make_user):
    member = make_user(username="member", role="member")
    with SessionLocal() as db:
        db.add(
            WorkspaceInstance(
                user_id=member.id,
                slug="member",
                public_url="http://member.localhost:3181/",
                host="member.localhost",
                dsh_version="0.2.2-rc.3",
                node_version="24.22.3",
            )
        )
        db.commit()

    supervisor = DshSupervisor(
        get_settings().model_copy(update={"dsh_supervisor_enabled": False})
    )
    try:
        snapshot = supervisor.snapshot(member.id)
    finally:
        supervisor.shutdown()
    assert snapshot is not None
    assert snapshot["dsh_version"] == "0.2.2-rc.3"
    assert snapshot["node_version"] == "24.22.3"
