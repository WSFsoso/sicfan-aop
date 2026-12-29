from sqlalchemy import select
from sqlalchemy.orm import Session

from hub.models import Event, User


def record_event(db: Session, user_ids: set[str] | list[str], event_type: str, data: dict) -> None:
    for user_id in set(user_ids):
        db.add(Event(user_id=user_id, type=event_type, data=data))


def audience_for_conversation(db: Session, owner_id: str, shared: bool) -> set[str]:
    if not shared:
        return {owner_id}
    # Shared conversations are group-visible to members, but admin accounts
    # must not receive content-linked events for conversations they do not own.
    recipients = set(
        db.scalars(
            select(User.id).where(User.is_active.is_(True), User.role != "admin")
        ).all()
    )
    recipients.add(owner_id)
    return recipients
