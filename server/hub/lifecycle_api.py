from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from hub.config import get_settings
from hub.database import get_db
from hub.dependencies import get_admin, get_current_user
from hub.lifecycle import (
    LifecycleError,
    acknowledge_notice,
    admin_frozen_users,
    admin_summary,
    create_takeover_requests,
    current_state,
    deliver_pending_notice,
    lifecycle_for_user,
    purge_failed_count,
    request_admin_deletion,
    request_self_deletion,
    respond_takeover,
)
from hub.models import User
from hub.schemas import (
    AdminDeletionPreview,
    AdminDeletionRequest,
    AdminDeletionResult,
    FrozenUserOut,
    LifecycleInfo,
    SelfDeletionRequest,
    SelfDeletionResult,
    TakeoverCreated,
    TakeoverCreate,
)

lifecycle_router = APIRouter(prefix="/api/v1/lifecycle", tags=["lifecycle"])
admin_lifecycle_router = APIRouter(prefix="/api/v1/admin/lifecycle", tags=["admin-lifecycle"])


@lifecycle_router.get("/me", response_model=LifecycleInfo)
def my_lifecycle(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    deliver_pending_notice(db, user)
    return lifecycle_for_user(db, user)


@lifecycle_router.post("/notices/{notice_id}/ack", response_model=LifecycleInfo)
def acknowledge(
    notice_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        acknowledge_notice(db, user, notice_id)
    except LifecycleError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return lifecycle_for_user(db, user)


@lifecycle_router.post("/self-delete", response_model=SelfDeletionResult)
def self_delete(
    request: SelfDeletionRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        notice = request_self_deletion(
            db, user, password=request.password, confirmation=request.confirmation
        )
    except LifecycleError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return {
        "notice_id": notice.id,
        "account_state": user.account_state,
        "purge_eligible_at": notice.purge_eligible_at,
    }


@lifecycle_router.post("/takeover/{request_id}/accept", response_model=LifecycleInfo)
def accept_takeover(
    request_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        respond_takeover(db, user, request_id, True)
    except LifecycleError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return lifecycle_for_user(db, user)


@lifecycle_router.post("/takeover/{request_id}/reject", response_model=LifecycleInfo)
def reject_takeover(
    request_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        respond_takeover(db, user, request_id, False)
    except LifecycleError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return lifecycle_for_user(db, user)


@admin_lifecycle_router.get("/preview", response_model=AdminDeletionPreview)
def deletion_preview(
    _admin: User = Depends(get_admin), db: Session = Depends(get_db)
) -> dict:
    summary = admin_summary(db)
    return {
        **summary,
        "purge_failed": purge_failed_count(db),
        "state": current_state(db),
        "retention_modes": ["retain", "purge"],
    }


@admin_lifecycle_router.post("/delete-admin", response_model=AdminDeletionResult)
def delete_admin(
    request: AdminDeletionRequest,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return request_admin_deletion(
            db,
            get_settings(),
            admin,
            password=request.password,
            confirmation=request.confirmation,
            retention_mode=request.retention_mode,
        )
    except LifecycleError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@admin_lifecycle_router.get("/users", response_model=list[FrozenUserOut])
def frozen_users(
    _admin: User = Depends(get_admin), db: Session = Depends(get_db)
) -> list[User]:
    return admin_frozen_users(db)


@admin_lifecycle_router.post("/takeover", response_model=TakeoverCreated)
def request_takeover(
    request: TakeoverCreate,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict:
    try:
        ids = create_takeover_requests(db, admin, request.user_ids)
    except LifecycleError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return {"request_ids": ids}
