from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from hub.models import RefreshToken, User
from hub.security import hash_password


class AdminRecoveryError(RuntimeError):
    pass


def recover_admin_password(db: Session, username: str, new_password: str) -> User:
    if len(new_password) < 12:
        raise AdminRecoveryError("Password must contain at least 12 characters")
    user = db.scalar(select(User).where(User.username == username, User.role == "admin"))
    if user is None:
        raise AdminRecoveryError("Administrator not found")
    now = datetime.now(timezone.utc)
    user.password_hash = hash_password(new_password)
    user.token_version += 1
    user.is_active = True
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.commit()
    db.refresh(user)
    return user
