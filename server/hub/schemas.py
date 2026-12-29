from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


def normalize_email(value: EmailStr | None) -> str | None:
    return str(value).strip().lower() if value is not None else None


class OutModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=32, max_length=512)


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class UserCreate(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{3,64}$")
    display_name: str = Field(min_length=1, max_length=100)
    email: EmailStr | None = None
    password: str = Field(min_length=12, max_length=1024)
    role: Literal["member"] = "member"

    @field_validator("email")
    @classmethod
    def normalize_optional_email(cls, value: EmailStr | None) -> str | None:
        return normalize_email(value)


class UserOut(OutModel):
    id: str
    username: str
    display_name: str
    role: str
    account_state: str
    is_active: bool
    created_at: datetime


class OwnUserOut(UserOut):
    email: str | None


class AdminUserOut(UserOut):
    email: str | None
    email_verified_at: datetime | None
    dsh_web_configured: bool


class BootstrapAdminCreate(BaseModel):
    bootstrap_token: str = Field(min_length=32, max_length=512)
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{3,64}$")
    display_name: str = Field(min_length=1, max_length=100)
    email: EmailStr | None = None
    password: str = Field(min_length=12, max_length=1024)
    # Initial installation must provide SMTP authorization; the server validates
    # the connection, TLS mode and login before creating the administrator.
    smtp_host: str = Field(min_length=1, max_length=255)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = Field(min_length=1, max_length=320)
    smtp_password: str = Field(min_length=1, max_length=1024)
    smtp_from: EmailStr
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    public_base_url: str | None = Field(default=None, max_length=2048)

    @field_validator("email")
    @classmethod
    def normalize_bootstrap_email(cls, value: EmailStr | None) -> str | None:
        return normalize_email(value)

    @field_validator("smtp_host", "smtp_username", mode="before")
    @classmethod
    def strip_bootstrap_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("smtp_from")
    @classmethod
    def normalize_bootstrap_smtp_from(cls, value: EmailStr) -> str:
        return str(normalize_email(value))


class SmtpSettingsUpdate(BaseModel):
    smtp_host: str = Field(min_length=1, max_length=255)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = Field(min_length=1, max_length=320)
    smtp_password: str | None = Field(default=None, max_length=1024)
    smtp_from: EmailStr
    smtp_starttls: bool = True
    smtp_ssl: bool = False

    @field_validator("smtp_host", "smtp_username", mode="before")
    @classmethod
    def strip_smtp_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("smtp_from")
    @classmethod
    def normalize_smtp_from(cls, value: EmailStr) -> str:
        return str(normalize_email(value))


class SmtpInfo(BaseModel):
    configured: bool
    source: Literal["database", "environment", "none"]
    host: str
    port: int
    username: str
    from_addr: str
    starttls: bool
    ssl: bool
    password_configured: bool
    verified_at: datetime | None


class LinkCandidate(BaseModel):
    kind: str
    label: str
    url: str


class PublicBaseUrlUpdate(BaseModel):
    public_base_url: str = Field(default="", max_length=2048)


class NotificationSettingsOut(BaseModel):
    smtp: SmtpInfo
    public_base_url: str | None
    public_base_url_verified_at: datetime | None
    notifications_enabled: bool
    link_candidates: list[LinkCandidate]


class NotificationOut(OutModel):
    id: str
    kind: str
    subject: str
    body: str
    recipient: str
    email_status: str
    email_error: str | None
    user_id: str | None
    created_at: datetime


class NotificationListOut(BaseModel):
    items: list[NotificationOut]
    total: int


class BootstrapStatus(BaseModel):
    initialized: bool
    admin_exists: bool
    bootstrap_token_required: bool
    bootstrap_token_configured: bool
    state: str
    user_access_allowed: bool


class AdminDeletionRequest(BaseModel):
    password: str = Field(min_length=1, max_length=1024)
    confirmation: str = Field(min_length=1, max_length=100)
    retention_mode: Literal["retain", "purge"]


class AdminDeletionPreview(BaseModel):
    members: int
    frozen_members: int
    purge_failed: int = 0
    state: str
    retention_modes: list[str]


class SelfDeletionRequest(BaseModel):
    password: str = Field(min_length=1, max_length=1024)
    confirmation: str = Field(min_length=1, max_length=100)


class SelfDeletionResult(BaseModel):
    notice_id: str
    account_state: str
    purge_eligible_at: datetime | None


class ExportJobOut(BaseModel):
    id: str
    status: str
    bytes: int
    sha256: str | None
    error: str | None
    created_at: str | None
    ready_at: str | None
    expires_at: str | None
    downloaded_at: str | None
    downloadable: bool


class KnowledgeDocumentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    filename: str = Field(default="", max_length=255)
    content: str = Field(default="", max_length=20_000_000)
    content_base64: str | None = Field(default=None, max_length=20_000_000)
    mime_type: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_content_source(self) -> "KnowledgeDocumentCreate":
        has_text = bool(self.content.strip())
        has_binary = bool(self.content_base64 and self.content_base64.strip())
        if has_text and has_binary:
            raise ValueError("Provide either content or content_base64, not both")
        if not has_text and not has_binary:
            raise ValueError("Document content is required")
        return self


class KnowledgeDocumentOut(OutModel):
    id: str
    title: str
    filename: str
    mime_type: str
    size_bytes: int
    chunk_count: int
    status: str
    error: str | None = None
    created_at: datetime
    updated_at: datetime


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    document_id: str | None = None
    top_k: int = Field(default=8, ge=1, le=50)


class KnowledgeSearchResult(BaseModel):
    document_id: str
    title: str
    chunk_index: int
    score: float
    snippet: str


class KnowledgeSearchResponse(BaseModel):
    query: str
    results: list[KnowledgeSearchResult]
    # Retrieval actually used: "keyword" (BM25, also the fallback), "hybrid" or "full".
    mode: str = "keyword"


class KnowledgeAnswerRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    document_id: str | None = None
    top_k: int = Field(default=3, ge=1, le=5)


class KnowledgeCitation(BaseModel):
    title: str
    chunk_index: int


class KnowledgeAnswerResponse(BaseModel):
    query: str
    answer: str
    citations: list[KnowledgeCitation]
    invalid_citations: list[str] = []
    citations_valid: bool
    references: list[KnowledgeSearchResult]
    mode: str = "keyword"
    usage: dict[str, int] = {}


class KnowledgeUsageOut(BaseModel):
    documents: int
    bytes: int
    quota_bytes: int
    remaining_bytes: int


class AdminDeletionResult(BaseModel):
    job_id: str
    state: str
    retention_mode: str
    affected_members: int


class LifecycleNoticeOut(BaseModel):
    id: str
    status: str
    reason: str
    created_at: datetime
    delivered_at: datetime | None
    acknowledged_at: datetime | None
    purge_eligible_at: datetime | None


class LifecycleTakeoverOut(BaseModel):
    id: str
    status: str
    created_at: datetime


class LifecycleInfo(BaseModel):
    state: str
    account_state: str
    notice: LifecycleNoticeOut | None
    takeover: LifecycleTakeoverOut | None


class TakeoverCreate(BaseModel):
    user_ids: list[str] = Field(min_length=1, max_length=50)


class FrozenUserOut(BaseModel):
    id: str
    username: str
    display_name: str
    account_state: str
    created_at: datetime


class TakeoverCreated(BaseModel):
    request_ids: list[str]


class EmailUpdate(BaseModel):
    email: EmailStr

    @field_validator("email")
    @classmethod
    def normalize_required_email(cls, value: EmailStr) -> str:
        return str(normalize_email(value))


class InviteCreate(BaseModel):
    email: EmailStr
    role: Literal["member"] = "member"
    expires_hours: int = Field(default=72, ge=1, le=720)

    @field_validator("email")
    @classmethod
    def normalize_invite_email(cls, value: EmailStr) -> str:
        return str(normalize_email(value))


class InviteOut(OutModel):
    id: str
    email: str
    role: str
    created_by: str | None
    used_by: str | None
    expires_at: datetime
    used_at: datetime | None
    created_at: datetime


class InviteCreated(InviteOut):
    token: str
    invite_path: str
    invite_url: str
    email_sent: bool


class RegisterRequest(BaseModel):
    invite_token: str = Field(min_length=20, max_length=512)
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{3,64}$")
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=12, max_length=1024)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr

    @field_validator("email")
    @classmethod
    def normalize_forgot_email(cls, value: EmailStr) -> str:
        return str(normalize_email(value))


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=20, max_length=512)
    new_password: str = Field(min_length=12, max_length=1024)


class RecoveryLinkOut(BaseModel):
    token: str
    reset_path: str
    url: str
    expires_at: datetime


class DshWebUpdate(BaseModel):
    url: str | None = Field(default=None, max_length=2048)

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        if any(character.isspace() for character in value):
            raise ValueError("URL must not contain whitespace")
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("URL must be an absolute http or https URL")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("URL must not contain user credentials")
        return value


class WorkspaceInfo(BaseModel):
    user_id: str
    dsh_web_url: str | None
    dsh_web_configured: bool = False


class WorkspaceLaunchOut(BaseModel):
    ticket: str
    launch_url: str
    expires_at: datetime


class DshInstanceInfo(BaseModel):
    user_id: str
    username: str
    slug: str
    public_url: str | None
    host: str | None
    status: str
    healthy: bool
    desired_state: str
    internal_port: int | None
    pid: int | None
    token_version: int
    config_version: int
    running_version: int
    restart_count: int
    role_sessions_restored: int
    dsh_version: str | None = None
    node_version: str | None = None
    last_health_at: datetime | None
    last_error: str | None
    started_at: datetime | None
    stopped_at: datetime | None


class ModelCredentialUpdate(BaseModel):
    api_key: str = Field(min_length=20, max_length=512, pattern=r"^\S+$")


class ModelCredentialInfo(BaseModel):
    configured: bool
    source: Literal["personal", "platform", "none"]
    writable: bool
    message: str
    default_base_url: str


class ModelDefaultUpdate(BaseModel):
    api_key: str | None = Field(None, min_length=20, max_length=512, pattern=r"^\S+$")
    base_url: str = Field(min_length=1, max_length=500)
    clear_key: bool = False

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("base_url must be an absolute http or https URL")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("base_url must not contain user credentials")
        return value


class ModelDefaultInfo(BaseModel):
    key_configured: bool
    source: Literal["database", "environment", "none"]
    base_url: str
    updated_at: datetime | None


class AdminStats(BaseModel):
    version: str
    started_at: datetime
    users: int
    devices: int
    shared_devices: int
    conversations: int
    messages: int
    tasks_queued: int
    tasks_running: int
    tasks_finished: int
    database_bytes: int
    disk_free_bytes: int


class DeviceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    platform: str = Field(min_length=1, max_length=50)
    capabilities: list[str] = Field(default_factory=list, max_length=50)
    shared: bool = False


class DeviceOut(OutModel):
    id: str
    name: str
    platform: str
    capabilities: list[str]
    shared: bool
    last_seen_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class DeviceEnrolled(DeviceOut):
    device_key: str


class DeviceTokenOut(BaseModel):
    access_token: str
    token_type: str = "Device"
    expires_in: int
    scopes: list[str]


class PairingCodeOut(BaseModel):
    code: str
    expires_at: datetime


class DevicePairRequest(BaseModel):
    code: str = Field(min_length=8, max_length=32)
    name: str = Field(min_length=1, max_length=100)
    platform: str = Field(min_length=1, max_length=50)
    capabilities: list[str] = Field(default_factory=lambda: ["dsh.run"], max_length=20)


class ConversationCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    shared: bool = False


class ConversationUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    summary: str | None = Field(default=None, max_length=100_000)
    shared: bool | None = None


class ConversationOut(OutModel):
    id: str
    owner_id: str
    title: str
    summary: str
    shared: bool
    created_at: datetime
    updated_at: datetime


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    extra: dict[str, Any] = Field(default_factory=dict)


class ReplyRequest(MessageCreate):
    pass


class MessageOut(OutModel):
    id: str
    conversation_id: str
    author_id: str | None
    role: str
    content: str
    extra: dict[str, Any]
    created_at: datetime


class ReplyOut(BaseModel):
    user_message: MessageOut
    assistant_message: MessageOut


class TaskCreate(BaseModel):
    device_id: str
    conversation_id: str | None = None
    project_id: str | None = None
    kind: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,100}$")
    payload: dict[str, Any] = Field(default_factory=dict)


class TaskOut(OutModel):
    id: str
    owner_id: str
    device_id: str
    role_id: str | None
    project_id: str | None
    conversation_id: str | None
    kind: str
    payload: dict[str, Any]
    status: str
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class TaskResult(BaseModel):
    status: Literal["succeeded", "failed"]
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = Field(default=None, max_length=100_000)
    message: str | None = Field(default=None, min_length=1, max_length=100_000)


class EventOut(OutModel):
    id: int
    type: str
    data: dict[str, Any]
    created_at: datetime


class RoleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    card: dict[str, Any] = Field(default_factory=dict)
    policy: dict[str, Any] = Field(default_factory=dict)


class RoleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    card: dict[str, Any] | None = None
    policy: dict[str, Any] | None = None


class RoleOut(OutModel):
    id: str
    owner_id: str
    name: str
    description: str
    card: dict[str, Any]
    policy: dict[str, Any]
    has_avatar: bool
    active: bool
    created_at: datetime
    updated_at: datetime


class RoleActivateRequest(BaseModel):
    confirm: bool = False
    policy_hash: str = ""


class RoleActivationPreview(BaseModel):
    policy: dict[str, Any]
    policy_hash: str
    warnings: list[str]
    permissions: dict[str, Any]


class RoleTerminalTokenRequest(BaseModel):
    device_id: str


class RoleDeviceOut(BaseModel):
    id: str
    name: str
    platform: str
    capabilities: list[str]


class RoleTerminalTokenOut(BaseModel):
    access_token: str
    token_type: str = "Role"
    expires_in: int
    role_id: str
    device_id: str
    scopes: list[str]


class RoleTaskCreate(BaseModel):
    kind: Literal["dsh.run"] = "dsh.run"
    payload: dict[str, Any] = Field(default_factory=dict)
    project_id: str | None = None


class DeviceRoleRuntimeOut(BaseModel):
    role_id: str
    name: str
    card: dict[str, Any]
    policy: dict[str, Any]
    actor: str


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    workspace_path: str = Field(default="", max_length=1024)


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    workspace_path: str | None = Field(default=None, max_length=1024)


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str
    created_at: datetime
    updated_at: datetime


class ProjectRoleBindingCreate(BaseModel):
    role_id: str
    access: Literal["read", "write", "operator"] = "read"
    is_default: bool = False


class ProjectRoleBindingOut(BaseModel):
    id: str
    role_id: str
    role_name: str
    project_id: str
    access: str
    is_default: bool


class RoleProjectOut(ProjectOut):
    access: str
    is_default: bool


class RoleSessionSelfCreate(BaseModel):
    project_id: str
    session_id: str = Field(min_length=1, max_length=200)
    title: str = Field(default="", max_length=200)


class RoleSessionCreate(BaseModel):
    role_id: str
    session_id: str = Field(min_length=1, max_length=200)
    title: str = Field(default="", max_length=200)


class RoleSessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    role_id: str
    project_id: str
    session_id: str
    title: str
    status: str
    created_at: datetime
    last_active_at: datetime


class ProjectArchiveCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    archive_name: str = Field(min_length=1, max_length=255)
    archive_base64: str = Field(min_length=1)


class ProjectFileEntry(BaseModel):
    name: str
    path: str
    kind: Literal["file", "dir"]
    size: int = 0
    modified_at: datetime | None = None


class ProjectFileListing(BaseModel):
    path: str
    entries: list[ProjectFileEntry]
    truncated: bool = False


class ProjectFolderCreate(BaseModel):
    path: str = Field(min_length=1, max_length=1024)


class ProjectFileMove(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    destination: str = Field(min_length=1, max_length=1024)
