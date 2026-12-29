from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Response, status as http_status
from sqlalchemy import select
from sqlalchemy.orm import Session

from hub.config import get_settings
from hub.database import get_db
from hub.dependencies import get_active_user
from hub.model_credentials import (
    ModelCredentialFormatError,
    ModelCredentialNotConfigured,
    clear_personal_key,
    set_personal_key,
    status as credential_status,
)
from hub.models import User, WorkspaceInstance
from hub.schemas import (
    ModelCredentialInfo,
    ModelCredentialUpdate,
    WorkspaceInfo,
    WorkspaceLaunchOut,
)
from hub.workspace_store import (
    WorkspaceUrlError,
    bind_admin_url,
    configured_instance,
    normalize_dsh_url,
)
from hub.workspace_tickets import issue_ticket

router = APIRouter(prefix="/api/v1/workspace", tags=["workspace"])


def _credential_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (ModelCredentialNotConfigured, ModelCredentialFormatError)):
        return HTTPException(http_status.HTTP_409_CONFLICT, str(exc))
    return HTTPException(
        http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        "Unable to update the DSH model credential",
    )


def _public_workspace_url(db: Session, user: User) -> str | None:
    instance = db.scalar(
        select(WorkspaceInstance).where(WorkspaceInstance.user_id == user.id)
    )
    if instance is not None and instance.public_url:
        return instance.public_url
    if user.dsh_web_url:
        try:
            public_url, _, _ = normalize_dsh_url(user.dsh_web_url)
            return public_url
        except WorkspaceUrlError:
            return None
    return None


@router.get("", response_model=WorkspaceInfo)
def my_workspace(
    user: User = Depends(get_active_user), db: Session = Depends(get_db)
) -> WorkspaceInfo:
    public_url = _public_workspace_url(db, user)
    return WorkspaceInfo(
        user_id=user.id,
        dsh_web_url=public_url,
        dsh_web_configured=bool(public_url),
    )


@router.post("/launch", response_model=WorkspaceLaunchOut)
def launch_workspace(
    response: Response,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> WorkspaceLaunchOut:
    settings = get_settings()
    instance = configured_instance(db, user)
    if instance is None and user.dsh_web_url:
        try:
            instance = bind_admin_url(db, settings, user, user.dsh_web_url)
            db.commit()
        except WorkspaceUrlError:
            db.rollback()
            instance = None
    if instance is None or not instance.public_url:
        raise HTTPException(
            http_status.HTTP_409_CONFLICT, "DSH workspace is not configured"
        )
    ticket, expires_at = issue_ticket(settings, db, user, instance)
    parsed = urlsplit(instance.public_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    launch_url = f"{origin}/aop-launch?ticket={quote(ticket, safe='')}"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return WorkspaceLaunchOut(ticket=ticket, launch_url=launch_url, expires_at=expires_at)


@router.get("/model-credential", response_model=ModelCredentialInfo)
def my_model_credential(
    user: User = Depends(get_active_user), db: Session = Depends(get_db)
) -> dict:
    try:
        return credential_status(get_settings(), user, db)
    except (ModelCredentialNotConfigured, ModelCredentialFormatError, OSError) as exc:
        raise _credential_error(exc) from exc


@router.put("/model-credential", response_model=ModelCredentialInfo)
def update_model_credential(
    request: ModelCredentialUpdate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return set_personal_key(get_settings(), user, request.api_key, db)
    except (ModelCredentialNotConfigured, ModelCredentialFormatError, OSError) as exc:
        raise _credential_error(exc) from exc


@router.delete("/model-credential", response_model=ModelCredentialInfo)
def remove_model_credential(
    user: User = Depends(get_active_user), db: Session = Depends(get_db)
) -> dict:
    try:
        return clear_personal_key(get_settings(), user, db)
    except (ModelCredentialNotConfigured, ModelCredentialFormatError, OSError) as exc:
        raise _credential_error(exc) from exc
