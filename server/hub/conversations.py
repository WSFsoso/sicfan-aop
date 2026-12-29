from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from hub.config import get_settings
from hub.database import get_db
from hub.dependencies import get_active_user
from hub.events import audience_for_conversation, record_event
from hub.llm import LLMResponseError, LLMUnavailable, complete_chat_detailed
from hub.model_credentials import personal_key
from hub.model_defaults import ModelDefaultError, effective as effective_default
from hub.models import Conversation, Event, Message, User, utcnow
from hub.privacy import audit_admin_content_denied
from hub.usage import quota_exceeded, record_usage
from hub.schemas import (
    ConversationCreate,
    ConversationOut,
    ConversationUpdate,
    EventOut,
    MessageCreate,
    MessageOut,
    ReplyOut,
    ReplyRequest,
)

router = APIRouter(prefix="/api/v1", tags=["conversations"])


def resolve_provider(db: Session, settings, user: User) -> tuple[str, str]:
    """Resolve model credentials: personal key > admin default key > environment."""
    api_key = personal_key(settings, user)
    try:
        default = effective_default(db, settings)
    except ModelDefaultError:
        default = {"api_key": "", "base_url": settings.deepseek_base_url}
    api_key = api_key or default["api_key"]
    base_url = default["base_url"] or settings.deepseek_base_url
    return api_key, base_url


def conversation_for_user(
    db: Session,
    conversation_id: str,
    user: User,
    *,
    operation: str = "read",
) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    if conversation.owner_id == user.id:
        return conversation
    # Group-shared conversations are visible to non-admin members only. Admin
    # accounts do not inherit content access from the shared flag.
    if conversation.shared and user.role != "admin":
        return conversation
    audit_admin_content_denied(
        db, user, resource="conversation", resource_id=conversation.id, operation=operation
    )
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")


def save_message(
    db: Session,
    conversation: Conversation,
    author_id: str | None,
    role: str,
    content: str,
    extra: dict | None = None,
) -> Message:
    message = Message(
        conversation_id=conversation.id,
        author_id=author_id,
        role=role,
        content=content,
        extra=extra or {},
    )
    conversation.updated_at = utcnow()
    db.add(message)
    db.flush()
    record_event(
        db,
        audience_for_conversation(db, conversation.owner_id, conversation.shared),
        "message.created",
        {"conversation_id": conversation.id, "message_id": message.id},
    )
    db.commit()
    db.refresh(message)
    return message


@router.post("/conversations", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
def create_conversation(
    request: ConversationCreate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Conversation:
    conversation = Conversation(owner_id=user.id, title=request.title, shared=request.shared)
    db.add(conversation)
    db.flush()
    record_event(
        db,
        audience_for_conversation(db, conversation.owner_id, conversation.shared),
        "conversation.created",
        {"conversation_id": conversation.id},
    )
    db.commit()
    db.refresh(conversation)
    return conversation


@router.get("/conversations", response_model=list[ConversationOut])
def list_conversations(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[Conversation]:
    visibility = Conversation.owner_id == user.id
    if user.role != "admin":
        visibility = or_(visibility, Conversation.shared.is_(True))
    statement = (
        select(Conversation)
        .where(visibility)
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(statement))


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
def get_conversation(
    conversation_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Conversation:
    return conversation_for_user(db, conversation_id, user)


@router.patch("/conversations/{conversation_id}", response_model=ConversationOut)
def update_conversation(
    conversation_id: str,
    request: ConversationUpdate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Conversation:
    conversation = conversation_for_user(db, conversation_id, user, operation="update")
    if conversation.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can edit metadata")
    previous_audience = audience_for_conversation(db, conversation.owner_id, conversation.shared)
    for field, value in request.model_dump(exclude_unset=True).items():
        setattr(conversation, field, value)
    conversation.updated_at = utcnow()
    record_event(
        db,
        previous_audience | audience_for_conversation(db, conversation.owner_id, conversation.shared),
        "conversation.updated",
        {"conversation_id": conversation.id},
    )
    db.commit()
    db.refresh(conversation)
    return conversation


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
def list_messages(
    conversation_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[Message]:
    conversation_for_user(db, conversation_id, user)
    statement = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at, Message.id)
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(statement))


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=MessageOut,
    status_code=status.HTTP_201_CREATED,
)
def create_message(
    conversation_id: str,
    request: MessageCreate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Message:
    conversation = conversation_for_user(db, conversation_id, user, operation="write")
    return save_message(db, conversation, user.id, "user", request.content, request.extra)


def model_context(db: Session, conversation: Conversation) -> list[dict[str, str]]:
    context: list[dict[str, str]] = []
    if conversation.summary:
        context.append({"role": "system", "content": f"此前会话摘要：\n{conversation.summary}"})
    recent = list(
        db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(20)
        )
    )
    context.extend({"role": message.role, "content": message.content} for message in reversed(recent))
    return context


@router.post("/conversations/{conversation_id}/reply", response_model=ReplyOut)
async def reply(
    conversation_id: str,
    request: ReplyRequest,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> ReplyOut:
    conversation = conversation_for_user(db, conversation_id, user)
    settings = get_settings()
    if quota_exceeded(db, settings, user):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Monthly model token quota exceeded"
        )
    user_message = save_message(db, conversation, user.id, "user", request.content, request.extra)
    api_key, base_url = resolve_provider(db, settings, user)
    try:
        content, usage = await complete_chat_detailed(
            model_context(db, conversation), api_key=api_key or None, base_url=base_url or None
        )
    except LLMUnavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except LLMResponseError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    record_usage(
        db,
        settings,
        user.id,
        kind="reply",
        model=settings.deepseek_model,
        usage=usage,
        conversation_id=conversation.id,
    )
    assistant_message = save_message(
        db, conversation, None, "assistant", content, {"provider": "deepseek", "usage": usage}
    )
    return ReplyOut(user_message=user_message, assistant_message=assistant_message)


@router.post("/conversations/{conversation_id}/summarize", response_model=ConversationOut)
async def summarize(
    conversation_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Conversation:
    conversation = conversation_for_user(db, conversation_id, user)
    settings = get_settings()
    if quota_exceeded(db, settings, user):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Monthly model token quota exceeded"
        )
    recent = list(
        db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(200)
        )
    )
    recent.reverse()
    if not recent:
        raise HTTPException(status.HTTP_409_CONFLICT, "No messages to summarize")
    transcript = "\n".join(f"{message.role}: {message.content}" for message in recent)
    prompt = (
        "请整理以下会话，保留长期有效的用户要求、已做决定、未完成事项和重要事实。"
        "不要编造。用简洁中文输出，供后续会话作为上下文。\n\n"
        f"旧摘要：\n{conversation.summary}\n\n会话：\n{transcript}"
    )
    api_key, base_url = resolve_provider(db, settings, user)
    try:
        content, usage = await complete_chat_detailed(
            [{"role": "user", "content": prompt}], api_key=api_key or None, base_url=base_url or None
        )
    except LLMUnavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except LLMResponseError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    conversation.summary = content
    record_usage(
        db,
        settings,
        user.id,
        kind="summarize",
        model=settings.deepseek_model,
        usage=usage,
        conversation_id=conversation.id,
    )
    conversation.updated_at = utcnow()
    record_event(
        db,
        audience_for_conversation(db, conversation.owner_id, conversation.shared),
        "conversation.updated",
        {"conversation_id": conversation.id},
    )
    db.commit()
    db.refresh(conversation)
    return conversation


@router.get("/events", response_model=list[EventOut])
def list_events(
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> list[Event]:
    return list(
        db.scalars(
            select(Event)
            .where(Event.user_id == user.id, Event.id > after)
            .order_by(Event.id)
            .limit(limit)
        )
    )
