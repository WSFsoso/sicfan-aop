import argparse
import getpass
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from hub.config import get_settings
from hub.database import SessionLocal
from hub.admin_recovery import AdminRecoveryError, recover_admin_password
from hub.backup import (
    BackupError,
    backup_database,
    create_full_backup,
    decrypt_backup,
    inspect_full_backup,
    restore_full_backup,
    rotate_backup_key,
)
from hub.backup_crypto import BackupCryptoError
from hub.models import User
from hub.security import hash_password


def create_admin(args: argparse.Namespace) -> None:
    password = getpass.getpass("Admin password (minimum 12 characters): ")
    if len(password) < 12:
        raise SystemExit("Password must contain at least 12 characters")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match")
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.username == args.username)) is not None:
            raise SystemExit("Username already exists")
        user = User(
            username=args.username,
            display_name=args.display_name,
            password_hash=hash_password(password),
            role="admin",
        )
        db.add(user)
        db.commit()
        print(f"Created administrator: {user.username}")


def recover_admin(args: argparse.Namespace) -> None:
    password = getpass.getpass("New administrator password (minimum 12 characters): ")
    if len(password) < 12:
        raise SystemExit("Password must contain at least 12 characters")
    confirmation = getpass.getpass("Confirm new password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match")
    with SessionLocal() as db:
        try:
            user = recover_admin_password(db, args.username, password)
        except AdminRecoveryError as exc:
            raise SystemExit(str(exc)) from exc
    print(
        f"Recovered administrator: {user.username}. "
        "All existing refresh tokens and access tokens have been invalidated."
    )


def backup(args: argparse.Namespace) -> None:
    settings = get_settings()
    stamp = datetime.now(timezone.utc).date().isoformat()
    if args.full:
        default_name = f"data/backups/aop-full-{stamp}.tar.gz" + (".enc" if args.encrypt else "")
        output = Path(args.output) if args.output else Path(default_name)
        result = create_full_backup(
            settings,
            output,
            force=args.force,
            encrypt=args.encrypt,
            env_file=args.env_file,
        )
    else:
        if args.env_file:
            raise BackupError("--env-file requires --full")
        default_name = f"data/backups/aop-{stamp}.db" + (".enc" if args.encrypt else "")
        output = Path(args.output) if args.output else Path(default_name)
        result = backup_database(settings, output, force=args.force, encrypt=args.encrypt)
    print(f"Backup written to {result['output']} (encrypted={result['encrypted']})")


def restore_backup(args: argparse.Namespace) -> None:
    manifest = restore_full_backup(
        get_settings(),
        args.input,
        args.target_dir,
        encrypted=args.encrypted,
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


def inspect_backup(args: argparse.Namespace) -> None:
    manifest = inspect_full_backup(
        get_settings(),
        args.input,
        encrypted=args.encrypted,
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


def decrypt_backup_command(args: argparse.Namespace) -> None:
    decrypt_backup(args.input, args.output, get_settings(), force=args.force)
    print(f"Decrypted backup written to {args.output}")


def rotate_backup_key_command(args: argparse.Namespace) -> None:
    result = rotate_backup_key(args.input, args.output, get_settings(), force=args.force)
    print(f"Re-encrypted backup written to {result['output']}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="aop")
    subparsers = parser.add_subparsers(dest="command", required=True)
    admin_parser = subparsers.add_parser("create-admin")
    admin_parser.add_argument("--username", required=True)
    admin_parser.add_argument("--display-name", required=True)
    admin_parser.set_defaults(func=create_admin)
    recover_parser = subparsers.add_parser("recover-admin")
    recover_parser.add_argument("--username", required=True)
    recover_parser.set_defaults(func=recover_admin)
    backup_parser = subparsers.add_parser("backup")
    backup_parser.add_argument("--output", default=None)
    backup_parser.add_argument("--force", action="store_true")
    backup_parser.add_argument(
        "--full",
        action="store_true",
        help="Bundle SQLite + DSH_HOME + workspace + config snapshot instead of DB only",
    )
    backup_parser.add_argument(
        "--encrypt",
        action="store_true",
        help="Encrypt with HUB_BACKUP_ENCRYPTION_KEY (AES-256-GCM streaming)",
    )
    backup_parser.add_argument("--env-file", default=None, help="Deployment .env to include in a full bundle")
    backup_parser.set_defaults(func=backup)

    restore_parser = subparsers.add_parser("restore-backup")
    restore_parser.add_argument("--input", required=True)
    restore_parser.add_argument("--target-dir", required=True)
    restore_parser.add_argument("--encrypted", action="store_true")
    restore_parser.set_defaults(func=restore_backup)

    inspect_parser = subparsers.add_parser("inspect-backup")
    inspect_parser.add_argument("--input", required=True)
    inspect_parser.add_argument("--encrypted", action="store_true")
    inspect_parser.set_defaults(func=inspect_backup)

    decrypt_parser = subparsers.add_parser("decrypt-backup")
    decrypt_parser.add_argument("--input", required=True)
    decrypt_parser.add_argument("--output", required=True)
    decrypt_parser.add_argument("--force", action="store_true")
    decrypt_parser.set_defaults(func=decrypt_backup_command)

    rotate_parser = subparsers.add_parser(
        "rotate-backup-key",
        help="Re-encrypt an encrypted backup from HUB_BACKUP_ENCRYPTION_KEY_OLD to HUB_BACKUP_ENCRYPTION_KEY",
    )
    rotate_parser.add_argument("--input", required=True)
    rotate_parser.add_argument("--output", required=True)
    rotate_parser.add_argument("--force", action="store_true")
    rotate_parser.set_defaults(func=rotate_backup_key_command)

    args = parser.parse_args()
    try:
        args.func(args)
    except (BackupError, BackupCryptoError) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
