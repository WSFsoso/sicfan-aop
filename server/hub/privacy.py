"""Admin content-read boundary auditing.

Administrators manage accounts and workspace metadata but must never obtain
another user's conversation, message, task result, project or role content.
When an admin token targets a resource owned by someone else, the API still
returns 404 (no existence disclosure) and records a sanitized audit row that
contains only resource kind, operation and hashed ids.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from hub.models import LifecycleAudit, User
from hub.security import hash_token

ADMIN_CONTENT_DENIED = "admin.content.access_denied"


def audit_admin_content_denied(
    db: Session,
    actor: User,
    *,
    resource: str,
    resource_id: str,
    operation: str = "read",
) -> None:
    if actor.role != "admin":
        return
    db.add(
        LifecycleAudit(
            action=ADMIN_CONTENT_DENIED,
            actor_type="user",
            actor_hash=hash_token(actor.id),
            target_hash=hash_token(resource_id),
            metadata_json={"resource": resource, "operation": operation},
        )
    )
    db.commit()
