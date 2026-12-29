"""Background account export jobs.

The exported ZIP is written to a private directory, encrypted at rest with the
same streaming AES-GCM container used for backups (key derived from an AOP
server secret), and only decrypted for a single authenticated download.  Links
expire after ``HUB_EXPORT_JOB_TTL_MINUTES``; encrypted objects are deleted on
download or expiry.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from hub.account_export import ExportTooLarge, build_user_export
from hub.backup_crypto import BackupCryptoError, decrypt_file, encrypt_file
from hub.cards import safe_export_card
from hub.config import Settings, get_settings
from hub.database import SessionLocal
from hub.models import ExportJob, User, utcnow
from hub.observability import log_event

_ACTIVE_STATUSES = ("pending", "running")


class ExportError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _as_utc(value).isoformat()


def export_root(settings: Settings) -> Path:
    base = settings.export_dir.strip() or str(Path(tempfile.gettempdir()) / "aop-exports")
    root = Path(base).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root


def export_secret(settings: Settings) -> str:
    """Key material for encrypting export objects at rest on the server."""
    for candidate in (settings.credential_encryption_key, settings.backup_encryption_key):
        if candidate is not None:
            return candidate.get_secret_value()
    return settings.jwt_secret.get_secret_value()


def _object_path(settings: Settings, job_id: str) -> Path:
    return export_root(settings) / f"{job_id}.zip.enc"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def job_payload(job: ExportJob) -> dict:
    now = datetime.now(timezone.utc)
    expired = (
        job.status == "ready"
        and job.expires_at is not None
        and _as_utc(job.expires_at) <= now
    )
    status = "expired" if expired else job.status
    return {
        "id": job.id,
        "status": status,
        "bytes": int(job.bytes or 0),
        "sha256": job.sha256,
        "error": job.error,
        "created_at": _iso(job.created_at),
        "ready_at": _iso(job.ready_at),
        "expires_at": _iso(job.expires_at),
        "downloaded_at": _iso(job.downloaded_at),
        "downloadable": status == "ready" and job.downloaded_at is None,
    }


def _fail_job(job_id: str, message: str) -> None:
    with SessionLocal() as db:
        job = db.get(ExportJob, job_id)
        if job is not None:
            job.status = "failed"
            job.error = message[:500]
            db.commit()
            safe_export_card(db, job_id, job.user_id, False)
    log_event("account.export.failed", export_id=job_id, error=message[:200])


def _run_export_job(job_id: str, user_id: str) -> None:
    settings = get_settings()
    plain_path: Path | None = None
    try:
        with SessionLocal() as db:
            job = db.get(ExportJob, job_id)
            if job is None or job.status != "pending":
                return
            job.status = "running"
            db.commit()
            user = db.get(User, user_id)
            if user is None:
                raise RuntimeError("User no longer exists")
            archive = build_user_export(db, user, settings)
            try:
                handle, name = tempfile.mkstemp(
                    prefix=f".{job_id}.", suffix=".zip", dir=export_root(settings)
                )
                plain_path = Path(name)
                with os.fdopen(handle, "wb") as sink:
                    while chunk := archive.read(1024 * 1024):
                        sink.write(chunk)
            finally:
                archive.close()
        output = _object_path(settings, job_id)
        encrypt_file(plain_path, output, export_secret(settings))
        size = output.stat().st_size
        digest = _sha256_file(output)
        now = utcnow()
        with SessionLocal() as db:
            job = db.get(ExportJob, job_id)
            if job is None:
                output.unlink(missing_ok=True)
                return
            job.status = "ready"
            job.object_path = str(output)
            job.bytes = size
            job.sha256 = digest
            job.ready_at = now
            job.expires_at = now + timedelta(
                minutes=max(1, int(settings.export_job_ttl_minutes))
            )
            db.commit()
            safe_export_card(db, job_id, job.user_id, True)
        log_event("account.export.ready", export_id=job_id, bytes=size)
    except ExportTooLarge as exc:
        _fail_job(job_id, str(exc))
    except Exception as exc:  # noqa: BLE001 - job failures must be recorded, not crash the thread
        _fail_job(job_id, f"{type(exc).__name__}: {exc}")
    finally:
        if plain_path is not None:
            plain_path.unlink(missing_ok=True)


def create_export_job(db: Session, settings: Settings, user: User) -> ExportJob:
    expire_stale_exports(db, settings)
    active = db.scalar(
        select(ExportJob)
        .where(ExportJob.user_id == user.id, ExportJob.status.in_(_ACTIVE_STATUSES))
        .order_by(ExportJob.created_at.desc())
    )
    if active is not None:
        return active
    job = ExportJob(user_id=user.id, status="pending")
    db.add(job)
    db.commit()
    db.refresh(job)
    thread = threading.Thread(
        target=_run_export_job,
        args=(job.id, user.id),
        name="aop-export-job",
        daemon=True,
    )
    thread.start()
    return job


def list_export_jobs(db: Session, user: User, limit: int = 20) -> list[ExportJob]:
    return list(
        db.scalars(
            select(ExportJob)
            .where(ExportJob.user_id == user.id)
            .order_by(ExportJob.created_at.desc())
            .limit(limit)
        )
    )


def expire_stale_exports(db: Session, settings: Settings) -> int:
    """Mark expired jobs and delete their encrypted objects."""
    del settings  # kept for a uniform (db, settings) call signature
    now = datetime.now(timezone.utc)
    changed = 0
    for job in db.scalars(select(ExportJob).where(ExportJob.status == "ready")):
        if job.expires_at is None or _as_utc(job.expires_at) > now:
            continue
        if job.object_path:
            Path(job.object_path).unlink(missing_ok=True)
        job.status = "expired"
        job.object_path = None
        changed += 1
    if changed:
        db.commit()
    return changed


def export_download_path(
    db: Session, settings: Settings, user: User, export_id: str
) -> Path:
    """Decrypt a ready export for streaming and consume the one-time link."""
    job = db.get(ExportJob, export_id)
    if job is None or job.user_id != user.id:
        raise ExportError(404, "Export job not found")
    now = datetime.now(timezone.utc)
    if job.status == "ready" and job.expires_at is not None and _as_utc(job.expires_at) <= now:
        if job.object_path:
            Path(job.object_path).unlink(missing_ok=True)
        job.status = "expired"
        job.object_path = None
        db.commit()
        raise ExportError(410, "Export link has expired")
    if job.status == "downloaded":
        raise ExportError(410, "Export link has already been used")
    if job.status == "failed":
        raise ExportError(409, "Export job failed; create a new export")
    if job.status != "ready":
        raise ExportError(409, f"Export is not ready yet (status={job.status})")
    if not job.object_path:
        raise ExportError(410, "Export object is no longer available")
    encrypted_path = Path(job.object_path)
    plain_path = export_root(settings) / f".{job.id}.download.zip"
    try:
        decrypt_file(encrypted_path, plain_path, export_secret(settings))
    except (BackupCryptoError, OSError) as exc:
        plain_path.unlink(missing_ok=True)
        log_event("account.export.decrypt_failed", export_id=job.id)
        raise ExportError(500, "Unable to prepare export download") from exc
    consumed = db.execute(
        update(ExportJob)
        .where(
            ExportJob.id == job.id,
            ExportJob.status == "ready",
            ExportJob.downloaded_at.is_(None),
        )
        .values(status="downloaded", downloaded_at=now, object_path=None)
    )
    if consumed.rowcount != 1:
        plain_path.unlink(missing_ok=True)
        raise ExportError(410, "Export link has already been used")
    db.commit()
    encrypted_path.unlink(missing_ok=True)
    log_event("account.export.downloaded", export_id=job.id, bytes=int(job.bytes or 0))
    return plain_path


def stream_file(path: Path, chunk_size: int = 64 * 1024):
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(chunk_size):
                yield chunk
    finally:
        path.unlink(missing_ok=True)
