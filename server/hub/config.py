from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="HUB_",
        env_file=".env",
        extra="ignore",
    )

    jwt_secret: SecretStr = Field(min_length=32)
    bootstrap_token: SecretStr | None = Field(default=None, min_length=32)
    credential_encryption_key: SecretStr | None = Field(default=None, min_length=32)
    # Dedicated key for encrypted backups (aop backup --encrypt / --full --encrypt).
    # Keep it separate from the credential key and store an offline copy.
    backup_encryption_key: SecretStr | None = Field(default=None, min_length=32)
    # Previous backup key, only read by `aop rotate-backup-key` to re-encrypt old
    # archives; remove it from the environment once rotation is finished.
    backup_encryption_key_old: SecretStr | None = Field(default=None, min_length=32)
    database_url: str = "sqlite:///./data/hub.db"
    access_token_minutes: int = 30
    refresh_token_days: int = 30
    deepseek_api_key: SecretStr | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    allowed_origins: str = ""
    max_body_bytes: int = 1_048_576
    public_base_url: str = ""
    dsh_home_root: str = ""
    workspace_root: str = ""
    export_max_bytes: int = 536_870_912
    # Background account-export jobs: encrypted object directory and link TTL.
    export_dir: str = ""
    export_job_ttl_minutes: int = 30
    lifecycle_worker_enabled: bool = True
    lifecycle_worker_seconds: int = 60
    device_token_minutes: int = 15
    role_token_minutes: int = 15
    task_timeout_seconds: int = 3600
    task_sweeper_seconds: int = 30
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: SecretStr | None = None
    smtp_from: str = ""
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    launch_ticket_seconds: int = Field(default=45, ge=30, le=60)
    dsh_supervisor_enabled: bool = True
    dsh_supervisor_seconds: int = 15
    dsh_node_bin: str = ""
    dsh_entry_bin: str = ""
    dsh_port_start: int = 3300
    dsh_port_count: int = 200
    dsh_start_timeout_seconds: int = 180
    dsh_health_timeout_seconds: float = 1.5
    dsh_health_failures: int = 3
    dsh_max_restart_attempts: int = 5
    dsh_restart_backoff_seconds: float = 5.0
    dsh_log_dir: str = ""
    dsh_log_max_bytes: int = 5_242_880
    dsh_log_backups: int = 3
    dsh_idle_seconds: int = 0
    dsh_rollout_enabled: bool = True
    dsh_gateway_enabled: bool = False
    dsh_gateway_host: str = "127.0.0.1"
    dsh_gateway_port: int = 3080
    # When set, new users automatically receive <username>.<host>[:port]/ as
    # their real DSH workspace (e.g. http://localhost:3181 or https://example.com).
    workspace_public_base_url: str = ""
    # Port-direct workspace mode: when > 0, new users receive
    # <scheme>://<workspace_public_base_url host>:<port>/ instead of a per-user
    # DNS label, and each workspace gets its own gateway listener in
    # [workspace_port_base, workspace_port_base + workspace_port_span). This
    # needs no wildcard DNS, so a bare virtual-net IP (Tailscale/WireGuard) is
    # enough. 0 keeps the subdomain mode.
    workspace_port_base: int = 0
    workspace_port_span: int = 200
    # Project workspace management: per-file upload, archive import and the
    # extracted size/number limits.
    project_file_max_bytes: int = 20_971_520
    project_archive_max_bytes: int = 33_554_432
    project_extract_max_bytes: int = 268_435_456
    project_extract_max_files: int = 5_000
    # Prometheus text metrics on GET /metrics; disabled when unset.
    metrics_token: SecretStr | None = Field(default=None, min_length=16)
    # Knowledge base: text/DOCX/PDF upload, chunking, BM25 keyword search.
    knowledge_max_bytes_per_user: int = 524_288_000
    knowledge_max_document_bytes: int = 10_485_760
    knowledge_chunk_chars: int = 1200
    knowledge_chunk_overlap: int = 120
    # Retrieval mode: keyword (built-in BM25), hybrid or full (delegate to the
    # external RAG service at knowledge_rag_url; falls back to keyword on error).
    knowledge_rag_mode: str = "keyword"
    knowledge_rag_url: str = ""
    knowledge_rag_token: SecretStr | None = None
    knowledge_rag_timeout_seconds: float = 20.0
    # When true, uploads return status="pending" and a background worker chunks
    # the stored text and mirrors it to the optional RAG service.
    knowledge_async_ingest: bool = False
    knowledge_worker_seconds: int = 2
    # Third-party plugin package store root (empty -> sibling of dsh_home_root).
    plugin_store_dir: str = ""
    # Background auto-update checks for link-installed third-party plugins.
    plugin_update_check_enabled: bool = True
    plugin_update_check_seconds: int = 86400
    # Model token accounting: monthly quota (0 = unlimited), price and alert threshold (USD).
    model_monthly_token_quota: int = 0
    model_price_usd_per_million: float = 0.0
    model_cost_alert_usd: float = 0.0
    # Application-level rate limits (in-memory, single hub/gateway process).
    rate_limit_enabled: bool = True
    login_max_failures: int = 5
    login_ip_max_failures: int = 20
    login_failure_window_seconds: int = 300
    forgot_max_requests: int = 5
    forgot_window_seconds: int = 300
    launch_max_requests: int = 60
    launch_window_seconds: int = 60

    @field_validator(
        "bootstrap_token",
        "credential_encryption_key",
        "backup_encryption_key",
        "backup_encryption_key_old",
        "deepseek_api_key",
        "metrics_token",
        "smtp_password",
        "knowledge_rag_token",
        mode="before",
    )
    @classmethod
    def _blank_secret_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("workspace_public_base_url", mode="before")
    @classmethod
    def _normalize_workspace_public_base_url(cls, value: object) -> str:
        if value is None:
            return ""
        return str(value).strip().rstrip("/")

    @field_validator("knowledge_rag_mode", mode="before")
    @classmethod
    def _normalize_knowledge_rag_mode(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        mode = value.strip().lower() or "keyword"
        if mode not in {"keyword", "hybrid", "full"}:
            raise ValueError("HUB_KNOWLEDGE_RAG_MODE must be keyword, hybrid or full")
        return mode

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)

    @property
    def cors_origins(self) -> list[str]:
        return [item.strip() for item in self.allowed_origins.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
