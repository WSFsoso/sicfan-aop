from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from hub.config import get_settings
from hub.database import get_db
from hub.dependencies import get_active_user, get_admin
from hub.gateway_server import ensure_workspace_gateway
from hub.models import User, utcnow
from hub.schemas import AdminUserOut, UserCreate, UserOut
from hub.security import hash_password
from hub.workspace_store import provision_workspace_for_user

router = APIRouter(prefix="/api/v1/users", tags=["users"])


@router.get("", response_model=list[UserOut])
def list_users(
    _user: User = Depends(get_active_user), db: Session = Depends(get_db)
) -> list[User]:
    return list(db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.username)))


@router.post("", response_model=AdminUserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    request: UserCreate,
    _admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> User:
    user = User(
        username=request.username,
        display_name=request.display_name,
        email=request.email,
        email_verified_at=utcnow() if request.email else None,
        password_hash=hash_password(request.password),
        role=request.role,
    )
    db.add(user)
    workspace = None
    try:
        db.flush()
        workspace = provision_workspace_for_user(db, get_settings(), user)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Username or email already exists") from exc
    if workspace is not None and workspace.gateway_port:
        ensure_workspace_gateway(workspace.gateway_port, workspace.id)
    db.refresh(user)
    return user
