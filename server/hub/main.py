import hmac
from pathlib import Path

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, text

from hub import __version__
from hub.account import router as account_router
from hub.admin import router as admin_router
from hub.auth import router as auth_router
from hub.bootstrap import router as bootstrap_router
from hub.cards import router as cards_router
from hub.config import get_settings
from hub.conversations import router as conversations_router
from hub.database import SessionLocal
from hub.devices import router as devices_router
from hub.dsh_admin import router as dsh_admin_router
from hub.gateway_server import (
    start_gateway_server,
    start_workspace_gateways,
    stop_gateway_server,
)
from hub.knowledge import router as knowledge_router
from hub.knowledge_worker import start_knowledge_worker
from hub.lifecycle import STATE_DORMANT, STATE_PURGE_GRACE
from hub.lifecycle_api import admin_lifecycle_router, lifecycle_router
from hub.lifecycle_worker import start_lifecycle_worker
from hub.metrics import gauge_lines, render_prometheus
from hub.notifications import router as notifications_router
from hub.observability import RequestContextMiddleware, configure_logging
from hub.paths import server_root
from hub.plugins_admin import router as plugins_admin_router
from hub.plugin_update_worker import (
    start_plugin_update_worker,
    stop_plugin_update_worker,
)
from hub.supervisor import get_supervisor
from hub.supervisor_worker import start_supervisor_worker, stop_supervisor_worker
from hub.task_timeout import start_task_timeout_worker
from hub.models import ExportJob, SystemLifecycle, User, WorkspaceInstance
from hub.projects import router as projects_router
from hub.project_files import router as project_files_router
from hub.roles import role_task_router, router as roles_router
from hub.tasks import router as tasks_router
from hub.users import router as users_router
from hub.workspace import router as workspace_router

settings = get_settings()
configure_logging()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    start_lifecycle_worker()
    start_knowledge_worker()
    start_task_timeout_worker()
    start_supervisor_worker()
    start_plugin_update_worker()
    start_gateway_server()
    start_workspace_gateways()
    try:
        yield
    finally:
        stop_gateway_server()
        stop_supervisor_worker()
        stop_plugin_update_worker()
        get_supervisor().shutdown()


app = FastAPI(
    title="SicFAN",
    version=__version__,
    description="Orchestrates terminal agents, accounts, and tasks; never executes terminal work.",
    lifespan=lifespan,
)


@app.middleware("http")
async def limit_request_body(request: Request, call_next):
    content_length = request.headers.get("content-length")
    limit = settings.max_body_bytes
    if request.method == "POST" and request.url.path == "/api/v1/knowledge/documents":
        # Base64 adds ~33% overhead over the raw per-document byte limit.
        limit = max(limit, int(settings.knowledge_max_document_bytes * 1.5) + 65_536)
    if request.method == "POST" and request.url.path == "/api/v1/admin/plugins/install":
        limit = max(limit, 28 * 1024 * 1024)
    if request.method == "POST" and request.url.path == "/api/v1/projects/import":
        # Archives travel as base64 JSON.
        limit = max(limit, int(settings.project_archive_max_bytes * 1.4) + 65_536)
    if (
        request.method == "POST"
        and request.url.path.startswith("/api/v1/projects/")
        and request.url.path.endswith("/files/upload")
    ):
        limit = max(limit, int(settings.project_file_max_bytes) + 65_536)
    if (
        request.method == "POST"
        and request.url.path.startswith("/api/v1/device/tasks/")
        and request.url.path.endswith("/artifacts")
    ):
        limit = max(limit, int(settings.project_file_max_bytes) + 65_536)
    try:
        too_large = content_length is not None and int(content_length) > limit
    except ValueError:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": "Invalid Content-Length"})
    if too_large:
        return JSONResponse(status_code=status.HTTP_413_CONTENT_TOO_LARGE, content={"detail": "Request too large"})
    return await call_next(request)


@app.middleware("http")
async def require_administrator_setup(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/v1/") and not path.startswith("/api/v1/bootstrap"):
        with SessionLocal() as db:
            initialized = db.scalar(select(User.id).where(User.role == "admin")) is not None
            if not initialized:
                lifecycle = db.get(SystemLifecycle, "default")
                limited_user_access = lifecycle is not None and lifecycle.state in {
                    STATE_DORMANT,
                    STATE_PURGE_GRACE,
                }
                if not limited_user_access:
                    return JSONResponse(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        content={"detail": "setup_required"},
                    )
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/web"):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
        )
        # Static shell assets (index.html, app.js, style.css) must revalidate on
        # every load. Without an explicit policy browsers apply heuristic
        # freshness (~10% of Last-Modified age), which keeps stale app.js for
        # hours after a deploy even though the server already has the new code.
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


# Added last so it is the outermost middleware: every response (including
# errors from inner middleware) gets X-Request-ID and one access log line.
app.add_middleware(RequestContextMiddleware)

if settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Device-Key"],
    )

app.include_router(auth_router)
app.include_router(bootstrap_router)
app.include_router(account_router)
app.include_router(lifecycle_router)
app.include_router(admin_lifecycle_router)
app.include_router(projects_router)
app.include_router(project_files_router)
app.include_router(roles_router)
app.include_router(role_task_router)
app.include_router(users_router)
app.include_router(admin_router)
app.include_router(dsh_admin_router)
app.include_router(workspace_router)
app.include_router(conversations_router)
app.include_router(devices_router)
app.include_router(tasks_router)
app.include_router(knowledge_router)
app.include_router(cards_router)
app.include_router(notifications_router)
app.include_router(plugins_admin_router)

web_dir = server_root() / "web"
app.mount("/web", StaticFiles(directory=web_dir, html=True), name="web")


@app.get("/")
def root() -> RedirectResponse:
    return RedirectResponse("/web/", status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@app.get("/healthz")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz")
def ready() -> dict[str, str]:
    with SessionLocal() as db:
        db.execute(text("SELECT 1"))
    return {"status": "ready"}


@app.get("/metrics")
def metrics(request: Request) -> PlainTextResponse:
    settings = get_settings()
    token = settings.metrics_token
    if token is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    supplied = request.headers.get("authorization", "")
    expected = f"Bearer {token.get_secret_value()}"
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Metrics token required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    with SessionLocal() as db:
        instance_rows = db.execute(
            select(WorkspaceInstance.status, func.count()).group_by(WorkspaceInstance.status)
        ).all()
        user_rows = db.execute(select(User.role, func.count()).group_by(User.role)).all()
        export_rows = db.execute(
            select(ExportJob.status, func.count()).group_by(ExportJob.status)
        ).all()
    extra: list[str] = []
    extra += gauge_lines(
        "aop_dsh_instances",
        "DSH supervisor instances by status.",
        {str(key): int(value) for key, value in instance_rows},
    )
    extra += gauge_lines(
        "aop_users",
        "AOP users by role.",
        {str(key): int(value) for key, value in user_rows},
    )
    extra += gauge_lines(
        "aop_export_jobs",
        "Account export jobs by status.",
        {str(key): int(value) for key, value in export_rows},
    )
    return PlainTextResponse(
        render_prometheus(extra),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
