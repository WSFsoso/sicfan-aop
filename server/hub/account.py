from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from hub.account_export import ExportTooLarge, build_user_export
from hub.config import get_settings
from hub.database import get_db
from hub.dependencies import get_current_user
from hub.exports import (
    ExportError,
    create_export_job,
    export_download_path,
    job_payload,
    list_export_jobs,
    stream_file,
)
from hub.models import ExportJob, User
from hub.schemas import ExportJobOut
from hub.usage import usage_summary

router = APIRouter(prefix="/api/v1/account", tags=["account"])


def _stream(buffer):
    try:
        while chunk := buffer.read(64 * 1024):
            yield chunk
    finally:
        buffer.close()


@router.get("/export")
def export_my_data(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> StreamingResponse:
    try:
        archive = build_user_export(db, user, get_settings())
    except ExportTooLarge as exc:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "Unable to build data export"
        ) from exc
    filename = f"aop-export-{user.username}.zip"
    return StreamingResponse(
        _stream(archive),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
        background=BackgroundTask(archive.close),
    )


@router.get("/usage")
def my_usage(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    """Current-month model token usage, quota and estimated cost for this user."""
    return usage_summary(db, get_settings(), user)


@router.post(
    "/exports", response_model=ExportJobOut, status_code=status.HTTP_201_CREATED
)
def create_export_job_route(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    """Create a background export job; the ZIP is encrypted at rest until download."""
    job = create_export_job(db, get_settings(), user)
    return job_payload(job)


@router.get("/exports", response_model=list[ExportJobOut])
def list_export_jobs_route(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> list[dict]:
    return [job_payload(job) for job in list_export_jobs(db, user)]


@router.get("/exports/{export_id}", response_model=ExportJobOut)
def get_export_job_route(
    export_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    job = db.get(ExportJob, export_id)
    if job is None or job.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Export job not found")
    return job_payload(job)


@router.get("/exports/{export_id}/download")
def download_export(
    export_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    try:
        plain_path = export_download_path(db, get_settings(), user, export_id)
    except ExportError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    filename = f"aop-export-{user.username}.zip"
    return StreamingResponse(
        stream_file(plain_path),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
        background=BackgroundTask(lambda: plain_path.unlink(missing_ok=True)),
    )
