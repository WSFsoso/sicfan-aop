import json
import sqlite3
import sys
from pathlib import Path

import pytest

from hub.backup import (
    BackupError,
    backup_database,
    create_full_backup,
    decrypt_backup,
    inspect_full_backup,
    restore_full_backup,
    rotate_backup_key,
)
from hub.backup_crypto import BackupCryptoError, decrypt_file, encrypt_file, rotate_file
from hub.cli import main as cli_main
from hub.config import Settings


def _settings(tmp_path: Path, key: str | None = "backup-key-for-tests-0123456789abcdef") -> Settings:
    return Settings(
        jwt_secret="test-only-secret-with-at-least-32-characters",
        backup_encryption_key=key,
        database_url=f"sqlite:///{(tmp_path / 'hub.db').as_posix()}",
        dsh_home_root=str(tmp_path / "dsh-home"),
        workspace_root=str(tmp_path / "workspaces"),
    )


def test_backup_crypto_roundtrip_and_tamper_detection(tmp_path):
    secret = "backup-key-for-tests-0123456789abcdef"
    source = tmp_path / "plain.bin"
    payload = bytes(range(256)) * 3000  # ~768 KiB, spans multiple chunks
    source.write_bytes(payload)
    encrypted = tmp_path / "payload.enc"
    encrypt_file(source, encrypted, secret, chunk_size=128 * 1024)
    assert encrypted.read_bytes() != payload
    assert b"\x00\x01\x02\x03" not in encrypted.read_bytes()
    decrypted = tmp_path / "restored.bin"
    decrypt_file(encrypted, decrypted, secret)
    assert decrypted.read_bytes() == payload

    with pytest.raises(BackupCryptoError):
        decrypt_file(encrypted, tmp_path / "wrong.bin", "another-key-0123456789abcdef0123456789")
    assert not (tmp_path / "wrong.bin").exists()

    original = encrypted.read_bytes()
    tampered = bytearray(original)
    tampered[-20] ^= 0x01
    bad = tmp_path / "tampered.enc"
    bad.write_bytes(tampered)
    with pytest.raises(BackupCryptoError):
        decrypt_file(bad, tmp_path / "bad.bin", secret)
    assert not (tmp_path / "bad.bin").exists()

    truncated = tmp_path / "truncated.enc"
    truncated.write_bytes(original[:-5])
    with pytest.raises(BackupCryptoError):
        decrypt_file(truncated, tmp_path / "trunc.bin", secret)

    trailing = tmp_path / "trailing.enc"
    trailing.write_bytes(original + b"x")
    with pytest.raises(BackupCryptoError):
        decrypt_file(trailing, tmp_path / "trail.bin", secret)


def test_encrypted_full_backup_restore_and_no_plaintext_leak(tmp_path):
    db_path = tmp_path / "hub.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO items (value) VALUES ('DB_SECRET_2f9a')")
    dsh_home = tmp_path / "dsh-home"
    (dsh_home / "alice" / "profiles").mkdir(parents=True)
    (dsh_home / "alice" / "profiles" / "settings.json").write_text(
        '{"note": "DSH_SECRET_17bd"}', encoding="utf-8"
    )
    workspace = tmp_path / "workspaces"
    (workspace / "alice").mkdir(parents=True)
    (workspace / "alice" / "notes.txt").write_text("WORKSPACE_SECRET_44ce", encoding="utf-8")
    env_file = tmp_path / "aop.env"
    env_file.write_text("HUB_PUBLIC_BASE_URL=https://hub.example.com\nHUB_ENV_SECRET=ENVFILE_SECRET_8a10\n", encoding="utf-8")
    monkeypatch_key = "env-secret-value-0123456789abcdef"
    import os

    os.environ["HUB_BACKUP_ENCRYPTION_KEY"] = monkeypatch_key
    settings = _settings(tmp_path)
    bundle = tmp_path / "aop-full.tar.gz.enc"
    created = create_full_backup(settings, bundle, encrypt=True, env_file=env_file)
    assert bundle.is_file()
    raw = bundle.read_bytes()
    for plaintext in (
        b"DB_SECRET_2f9a",
        b"DSH_SECRET_17bd",
        b"WORKSPACE_SECRET_44ce",
        b"ENVFILE_SECRET_8a10",
        monkeypatch_key.encode(),
    ):
        assert plaintext not in raw

    manifest = inspect_full_backup(settings, bundle, encrypted=True)
    assert manifest["format"] == "aop-full-backup-v1"
    assert manifest["database"]["sha256"] == created["manifest"]["database"]["sha256"]
    assert manifest["trees"]["dsh_home"]["files"] == 1
    assert manifest["trees"]["workspace"]["files"] == 1
    assert manifest["env_file"]["path"] == "config/aop.env"
    assert "HUB_BACKUP_ENCRYPTION_KEY" in manifest["environment"]["keys"]

    target = tmp_path / "restore"
    restored = restore_full_backup(settings, bundle, target, encrypted=True)
    assert restored["format"] == "aop-full-backup-v1"
    with sqlite3.connect(target / "db" / "hub.db") as connection:
        value = connection.execute("SELECT value FROM items").fetchone()[0]
    assert value == "DB_SECRET_2f9a"
    assert "DSH_SECRET_17bd" in (target / "dsh_home" / "alice" / "profiles" / "settings.json").read_text(encoding="utf-8")
    assert (target / "workspace" / "alice" / "notes.txt").read_text(encoding="utf-8") == "WORKSPACE_SECRET_44ce"
    env_snapshot = json.loads((target / "config" / "environment.json").read_text(encoding="utf-8"))
    assert env_snapshot["HUB_BACKUP_ENCRYPTION_KEY"] == monkeypatch_key
    assert "ENVFILE_SECRET_8a10" in (target / "config" / "aop.env").read_text(encoding="utf-8")

    wrong = _settings(tmp_path, key="different-key-0123456789abcdef01234567")
    with pytest.raises(BackupCryptoError):
        inspect_full_backup(wrong, bundle, encrypted=True)
    with pytest.raises(BackupCryptoError):
        restore_full_backup(wrong, bundle, tmp_path / "restore-wrong", encrypted=True)
    with pytest.raises(BackupError):
        restore_full_backup(settings, bundle, target, encrypted=True)


def test_encrypted_database_backup_and_missing_key(tmp_path):
    db_path = tmp_path / "hub.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO items (value) VALUES ('DB_SECRET_2f9a')")
    settings = _settings(tmp_path)
    output = tmp_path / "hub.db.enc"
    backup_database(settings, output, encrypt=True)
    assert b"DB_SECRET_2f9a" not in output.read_bytes()
    plain = tmp_path / "restored.db"
    decrypt_backup(output, plain, settings)
    with sqlite3.connect(plain) as connection:
        assert connection.execute("SELECT value FROM items").fetchone()[0] == "DB_SECRET_2f9a"
    with pytest.raises(BackupError):
        backup_database(settings, output, encrypt=True)

    no_key = _settings(tmp_path, key=None)
    with pytest.raises(BackupError):
        backup_database(no_key, tmp_path / "other.db.enc", encrypt=True)
    with pytest.raises(BackupError):
        create_full_backup(no_key, tmp_path / "other.tar.gz.enc", encrypt=True)


def test_cli_backup_inspect_restore_roundtrip(tmp_path, monkeypatch, capsys):
    db_path = tmp_path / "hub.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO items (value) VALUES ('CLI_SECRET_51aa')")
    (tmp_path / "dsh-home" / "alice").mkdir(parents=True)
    (tmp_path / "dsh-home" / "alice" / "profile.txt").write_text("dsh", encoding="utf-8")
    (tmp_path / "workspaces" / "alice").mkdir(parents=True)
    (tmp_path / "workspaces" / "alice" / "file.txt").write_text("workspace", encoding="utf-8")
    settings = _settings(tmp_path)
    monkeypatch.setattr("hub.cli.get_settings", lambda: settings)
    bundle = tmp_path / "cli-backup.tar.gz.enc"

    monkeypatch.setattr(
        sys,
        "argv",
        ["aop", "backup", "--full", "--encrypt", "--output", str(bundle)],
    )
    cli_main()
    assert bundle.is_file()
    assert "Backup written to" in capsys.readouterr().out

    monkeypatch.setattr(
        sys, "argv", ["aop", "inspect-backup", "--input", str(bundle), "--encrypted"]
    )
    cli_main()
    manifest = json.loads(capsys.readouterr().out)
    assert manifest["format"] == "aop-full-backup-v1"

    target = tmp_path / "cli-restore"
    monkeypatch.setattr(
        sys,
        "argv",
        ["aop", "restore-backup", "--input", str(bundle), "--target-dir", str(target), "--encrypted"],
    )
    cli_main()
    restored_manifest = json.loads(capsys.readouterr().out)
    assert restored_manifest["format"] == "aop-full-backup-v1"
    with sqlite3.connect(target / "db" / "hub.db") as connection:
        assert connection.execute("SELECT value FROM items").fetchone()[0] == "CLI_SECRET_51aa"


def test_rotate_backup_key_reencrypts_without_plaintext(tmp_path):
    old_key = "old-backup-key-0123456789abcdef012345"
    new_key = "new-backup-key-0123456789abcdef012345"
    payload = b"ROTATE_SECRET_9f2c" * 40000  # multi-chunk
    source = tmp_path / "plain.bin"
    source.write_bytes(payload)
    first = tmp_path / "first.enc"
    encrypt_file(source, first, old_key, chunk_size=64 * 1024)

    rotated = tmp_path / "rotated.enc"
    rotate_file(first, rotated, old_key, new_key)
    raw = rotated.read_bytes()
    assert raw.startswith(b"AOPBKV1\n")
    assert b"ROTATE_SECRET" not in raw
    assert raw != first.read_bytes()

    restored = tmp_path / "restored.bin"
    decrypt_file(rotated, restored, new_key)
    assert restored.read_bytes() == payload
    with pytest.raises(BackupCryptoError):
        decrypt_file(rotated, tmp_path / "old.bin", old_key)

    with pytest.raises(BackupCryptoError):
        rotate_file(first, tmp_path / "bad.enc", "wrong-key-0123456789abcdef0123456789", new_key)
    assert not (tmp_path / "bad.enc").exists()
    with pytest.raises(BackupCryptoError):
        rotate_file(first, tmp_path / "same.enc", old_key, old_key)
    assert not (tmp_path / "same.enc").exists()

    # backup-level rotation: old key comes from HUB_BACKUP_ENCRYPTION_KEY_OLD
    settings = Settings(
        jwt_secret="test-only-secret-with-at-least-32-characters",
        backup_encryption_key=new_key,
        database_url=f"sqlite:///{(tmp_path / 'hub.db').as_posix()}",
        dsh_home_root=str(tmp_path / "dsh-home"),
        workspace_root=str(tmp_path / "workspaces"),
    )
    with pytest.raises(BackupError):
        rotate_backup_key(first, tmp_path / "no-old.enc", settings)
    settings_old = Settings(
        jwt_secret="test-only-secret-with-at-least-32-characters",
        backup_encryption_key=new_key,
        backup_encryption_key_old=old_key,
        database_url=f"sqlite:///{(tmp_path / 'hub.db').as_posix()}",
        dsh_home_root=str(tmp_path / "dsh-home"),
        workspace_root=str(tmp_path / "workspaces"),
    )
    result = rotate_backup_key(first, tmp_path / "backup-rotated.enc", settings_old)
    assert result["encrypted"] is True
    decrypt_file(tmp_path / "backup-rotated.enc", tmp_path / "backup-restored.bin", new_key)
    assert (tmp_path / "backup-restored.bin").read_bytes() == payload
    same = Settings(
        jwt_secret="test-only-secret-with-at-least-32-characters",
        backup_encryption_key=new_key,
        backup_encryption_key_old=new_key,
        database_url=f"sqlite:///{(tmp_path / 'hub.db').as_posix()}",
        dsh_home_root=str(tmp_path / "dsh-home"),
        workspace_root=str(tmp_path / "workspaces"),
    )
    with pytest.raises(BackupError):
        rotate_backup_key(first, tmp_path / "same-settings.enc", same)

    # empty optional keys from env files must behave like "not configured"
    blank = Settings(
        jwt_secret="test-only-secret-with-at-least-32-characters",
        backup_encryption_key=new_key,
        backup_encryption_key_old="",
        database_url=f"sqlite:///{(tmp_path / 'hub.db').as_posix()}",
        dsh_home_root=str(tmp_path / "dsh-home"),
        workspace_root=str(tmp_path / "workspaces"),
    )
    assert blank.backup_encryption_key_old is None
    with pytest.raises(BackupError):
        rotate_backup_key(first, tmp_path / "blank-old.enc", blank)


def test_cli_rotate_backup_key(tmp_path, monkeypatch, capsys):
    old_key = "old-backup-key-0123456789abcdef012345"
    new_key = "new-backup-key-0123456789abcdef012345"
    payload = b"CLI_ROTATE_SECRET_a71e" * 2000
    source = tmp_path / "cli-plain.bin"
    source.write_bytes(payload)
    first = tmp_path / "cli-first.enc"
    encrypt_file(source, first, old_key, chunk_size=32 * 1024)
    settings = Settings(
        jwt_secret="test-only-secret-with-at-least-32-characters",
        backup_encryption_key=new_key,
        backup_encryption_key_old=old_key,
        database_url=f"sqlite:///{(tmp_path / 'hub.db').as_posix()}",
        dsh_home_root=str(tmp_path / "dsh-home"),
        workspace_root=str(tmp_path / "workspaces"),
    )
    monkeypatch.setattr("hub.cli.get_settings", lambda: settings)
    rotated = tmp_path / "cli-rotated.enc"
    monkeypatch.setattr(
        sys,
        "argv",
        ["aop", "rotate-backup-key", "--input", str(first), "--output", str(rotated)],
    )
    cli_main()
    assert "Re-encrypted backup written to" in capsys.readouterr().out
    restored = tmp_path / "cli-rotated-plain.bin"
    decrypt_file(rotated, restored, new_key)
    assert restored.read_bytes() == payload
