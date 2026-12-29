from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import time as real_time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
OLD_RELEASE = "/opt/aop/releases/old-1"
BACKUP_SNAPSHOT = "/var/backups/aop/hub-pre-alembic-20261225T000000Z.db"
BACKUP_SUMMARY = (
    "PRE_RELEASE_BACKUP_OK "
    f"snapshot={BACKUP_SNAPSHOT} "
    "archive=/var/backups/aop/aop-full-20261225T000000Z.tar.gz.enc "
    "alembic=e4f5a6b7c8d9 integrity=ok users=2\n"
)


@pytest.fixture()
def release_module(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "ubuntu_release_under_test", ROOT / "scripts" / "ubuntu_release.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "manifest.txt").write_text("digest  server/hub/main.py\n", encoding="utf-8")
    monkeypatch.setattr(module, "RUNTIME", runtime)
    return module


class FakeChannel:
    def __init__(self, code: int) -> None:
        self._code = code

    def recv_exit_status(self) -> int:
        return self._code


class FakeStream:
    def __init__(self, data: bytes, code: int = 0) -> None:
        self._data = data
        self.channel = FakeChannel(code)

    def read(self) -> bytes:
        data, self._data = self._data, b""
        return data


class FakeSFTP:
    def __init__(self, events: list) -> None:
        self.events = events

    def put(self, local: str, remote: str) -> None:
        self.events.append(("put", Path(local).name, remote))

    def close(self) -> None:
        self.events.append(("sftp-close",))


class FakeSSH:
    """Deterministic SSH double; `fail` breaks the next matching command once."""

    def __init__(self, *, fail: str | None = None, responses: dict[str, str] | None = None) -> None:
        self.events: list = []
        self.commands: list[str] = []
        self.closed = False
        self.fail = fail
        self.failed_once = False
        self.responses = responses or {}

    def open_sftp(self) -> FakeSFTP:
        return FakeSFTP(self.events)

    def exec_command(self, command, timeout=300, get_pty=True):
        self.commands.append(command)
        self.events.append(("run", command))
        body = ""
        if command.startswith("readlink -f"):
            body = f"{OLD_RELEASE}\n"
        if command == "sudo /usr/local/bin/aop-pre-release-backup":
            body = BACKUP_SUMMARY
        if "pragma integrity_check" in command:
            body = "e4f5a6b7c8d9 ok 2\n"
        for needle, response in self.responses.items():
            if needle in command:
                body = response
                break
        code = 0
        if self.fail and self.fail in command and not self.failed_once:
            code = 1
            self.failed_once = True
        stdout = FakeStream(b"", code)
        stderr = FakeStream(body.encode() if code == 0 else b"simulated failure\n", code)
        return stdout, stderr, FakeStream(b"", code)

    def close(self) -> None:
        self.closed = True


def _archive(tmp_path: Path) -> Path:
    path = tmp_path / "aop-20261225-120000-abcdef12.tar.gz"
    path.write_bytes(b"fake-tar")
    return path


def _install_fake_host(release_module, monkeypatch, ssh: FakeSSH) -> None:
    monkeypatch.setattr(release_module, "connect", lambda: ssh)
    fake_time = types.SimpleNamespace(
        sleep=lambda seconds: None,
        gmtime=real_time.gmtime,
        strftime=real_time.strftime,
    )
    monkeypatch.setattr(release_module, "time", fake_time)


def test_deploy_runs_backup_before_any_release_change(release_module, tmp_path, monkeypatch, capsys):
    ssh = FakeSSH()
    _install_fake_host(release_module, monkeypatch, ssh)
    release_module.deploy(_archive(tmp_path), {"server/hub/main.py": "0" * 64}, "a" * 64)
    out = capsys.readouterr().out
    assert "PRE_RELEASE_BACKUP_OK" in out
    assert "deployed /opt/aop/releases/20261225-120000-abcdef12" in out

    commands = ssh.commands
    backup_index = commands.index("sudo /usr/local/bin/aop-pre-release-backup")
    pip_index = next(i for i, c in enumerate(commands) if "pip install" in c)
    alembic_index = next(i for i, c in enumerate(commands) if "alembic -c alembic.ini upgrade head" in c)
    assert backup_index < pip_index < alembic_index
    assert any("sudo install -m 0755 /tmp/aop-pre-release-backup-aaaaaaaaaaaa.sh" in c for c in commands[:backup_index])
    puts = [event for event in ssh.events if event[0] == "put"]
    assert puts[0] == ("put", "aop-pre-release-backup.sh", "/tmp/aop-pre-release-backup-aaaaaaaaaaaa.sh")
    assert ssh.closed is True


def test_deploy_aborts_before_mutation_when_backup_fails(release_module, tmp_path, monkeypatch):
    ssh = FakeSSH(fail="sudo /usr/local/bin/aop-pre-release-backup")
    _install_fake_host(release_module, monkeypatch, ssh)
    with pytest.raises(RuntimeError, match="command failed"):
        release_module.deploy(_archive(tmp_path), {}, "b" * 64)
    assert ssh.commands[-1] == "sudo /usr/local/bin/aop-pre-release-backup"
    assert not any("mkdir -p /opt/aop/releases" in c for c in ssh.commands)
    assert not any("pip install" in c for c in ssh.commands)
    assert not any("alembic" in c for c in ssh.commands)
    assert not any("systemctl" in c for c in ssh.commands)
    assert ssh.closed is True


def test_deploy_rejects_backup_output_without_marker(release_module, tmp_path, monkeypatch):
    ssh = FakeSSH(responses={"sudo /usr/local/bin/aop-pre-release-backup": "unexpected output\n"})
    _install_fake_host(release_module, monkeypatch, ssh)
    with pytest.raises(RuntimeError, match="PRE_RELEASE_BACKUP_OK"):
        release_module.deploy(_archive(tmp_path), {}, "2" * 64)
    assert not any("mkdir -p /opt/aop/releases" in c for c in ssh.commands)
    assert not any("pip install" in c for c in ssh.commands)
    assert ssh.closed is True


def test_deploy_rolls_back_fully_when_migration_fails(release_module, tmp_path, monkeypatch, capsys):
    ssh = FakeSSH(fail="alembic -c alembic.ini upgrade head")
    _install_fake_host(release_module, monkeypatch, ssh)
    with pytest.raises(RuntimeError, match="command failed"):
        release_module.deploy(_archive(tmp_path), {}, "d" * 64)
    out = capsys.readouterr().out
    assert f"ROLLBACK_OK previous={OLD_RELEASE} restored=db" in out

    commands = ssh.commands
    alembic_index = next(i for i, c in enumerate(commands) if "alembic -c alembic.ini upgrade head" in c)
    tail = commands[alembic_index + 1:]
    assert tail[0] == "sudo systemctl stop aop aop-connector"
    restore_index = next(i for i, c in enumerate(tail) if "hub.db.failed-" in c)
    restore = tail[restore_index]
    assert "( [ ! -e /var/lib/aop/hub.db-wal ] || sudo mv /var/lib/aop/hub.db-wal" in restore
    assert "( [ ! -e /var/lib/aop/hub.db-shm ] || sudo mv /var/lib/aop/hub.db-shm" in restore
    assert f"install -m 0644 -o aop -g aop {BACKUP_SNAPSHOT} /var/lib/aop/hub.db" in restore
    verify_index = next(i for i, c in enumerate(tail) if "pragma integrity_check" in c)
    pip_old_index = next(
        i for i, c in enumerate(tail)
        if c == f"sudo /opt/aop/venv/bin/pip install -q --no-deps -e {OLD_RELEASE}/server"
    )
    symlink_index = tail.index(f"sudo ln -sfn {OLD_RELEASE} /opt/aop/current")
    restart_index = tail.index("sudo systemctl restart aop aop-connector")
    assert restore_index < verify_index < pip_old_index < symlink_index < restart_index
    assert tail[-2] == "curl -fsS --max-time 10 http://127.0.0.1:8787/readyz"
    assert tail[-1] == "systemctl is-active aop aop-connector"
    assert ssh.closed is True


def test_deploy_rolls_back_when_health_check_fails(release_module, tmp_path, monkeypatch, capsys):
    ssh = FakeSSH(fail="curl -fsS --max-time 10")
    _install_fake_host(release_module, monkeypatch, ssh)
    with pytest.raises(RuntimeError, match="command failed"):
        release_module.deploy(_archive(tmp_path), {}, "e" * 64)
    out = capsys.readouterr().out
    assert f"ROLLBACK_OK previous={OLD_RELEASE} restored=db" in out
    assert sum("systemctl restart aop aop-connector" in c for c in ssh.commands) == 2
    assert ssh.commands.count("sudo systemctl restart aop aop-connector") == 1
    assert ssh.commands.count("curl -fsS --max-time 10 http://127.0.0.1:8787/readyz") == 2
    assert any(f"pip install -q --no-deps -e {OLD_RELEASE}/server" in c for c in ssh.commands)
    assert ssh.closed is True


def test_deploy_skip_backup_reports_incomplete_rollback(release_module, tmp_path, monkeypatch, capsys):
    ssh = FakeSSH(fail="alembic -c alembic.ini upgrade head")
    _install_fake_host(release_module, monkeypatch, ssh)
    with pytest.raises(RuntimeError, match="rollback incomplete") as excinfo:
        release_module.deploy(_archive(tmp_path), {}, "f" * 64, skip_backup=True)
    assert "no pre-release snapshot" in str(excinfo.value)
    out = capsys.readouterr().out
    assert "pre-release backup skipped" in out
    assert "ROLLBACK_OK" not in out
    assert any(f"pip install -q --no-deps -e {OLD_RELEASE}/server" in c for c in ssh.commands)
    assert any("systemctl restart aop aop-connector" in c for c in ssh.commands)
    assert ssh.closed is True


def test_deploy_failure_before_pip_does_not_touch_install_or_services(release_module, tmp_path, monkeypatch, capsys):
    ssh = FakeSSH(fail="sha256sum -c")
    _install_fake_host(release_module, monkeypatch, ssh)
    with pytest.raises(RuntimeError, match="command failed"):
        release_module.deploy(_archive(tmp_path), {}, "1" * 64)
    assert "nothing to roll back" in capsys.readouterr().out
    assert not any("pip install" in c for c in ssh.commands)
    assert not any("ln -sfn" in c for c in ssh.commands)
    assert not any("systemctl restart" in c for c in ssh.commands)
    assert ssh.closed is True


def test_deploy_skip_backup_flag_skips_helper(release_module, tmp_path, monkeypatch, capsys):
    ssh = FakeSSH()
    _install_fake_host(release_module, monkeypatch, ssh)
    release_module.deploy(_archive(tmp_path), {}, "c" * 64, skip_backup=True)
    assert "pre-release backup skipped (--skip-backup)" in capsys.readouterr().out
    assert not any("aop-pre-release-backup" in c for c in ssh.commands)
    assert any("pip install" in c for c in ssh.commands)
    assert ssh.closed is True


def test_main_rejects_unknown_option(release_module, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["ubuntu_release.py", "deploy", "--nope"])
    with pytest.raises(SystemExit) as excinfo:
        release_module.main()
    assert "--skip-backup" in str(excinfo.value)


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash not available")
def test_pre_release_backup_script_syntax():
    script = ROOT / "deploy" / "aop-pre-release-backup.sh"
    result = subprocess.run([shutil.which("bash"), "-n", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
