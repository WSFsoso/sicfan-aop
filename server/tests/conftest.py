import os
import tempfile
from pathlib import Path

_test_dir = Path(tempfile.mkdtemp(prefix="dsh-hub-tests-"))
os.environ["HUB_JWT_SECRET"] = "test-only-secret-with-at-least-32-characters"
os.environ["HUB_BOOTSTRAP_TOKEN"] = "test-bootstrap-token-with-at-least-32-characters"
os.environ["HUB_DATABASE_URL"] = f"sqlite:///{(_test_dir / 'test.db').as_posix()}"
os.environ["HUB_DSH_HOME_ROOT"] = str(_test_dir / "dsh-homes")
os.environ["HUB_WORKSPACE_ROOT"] = str(_test_dir / "workspaces")
os.environ["HUB_LIFECYCLE_WORKER_ENABLED"] = "false"
os.environ["HUB_DSH_SUPERVISOR_ENABLED"] = "false"
os.environ["HUB_KNOWLEDGE_ASYNC_INGEST"] = "false"
os.environ["HUB_PLUGIN_UPDATE_CHECK_ENABLED"] = "false"
# Keep tests independent of a local server/.env (env vars win over env_file).
os.environ["HUB_PUBLIC_BASE_URL"] = ""

import pytest
from fastapi.testclient import TestClient

from hub.database import Base, SessionLocal, engine
from hub.dsh_compat import DshRuntimeInfo
from hub.main import app
from hub.metrics import reset_metrics
from hub.models import User
from hub.rate_limit import reset_rate_limiters
from hub.security import hash_password


@pytest.fixture(autouse=True)
def clean_database():
    reset_rate_limiters()
    reset_metrics()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture(autouse=True)
def stub_external_verifications(monkeypatch):
    """Avoid real network checks unless a test explicitly drives them."""
    monkeypatch.setattr("hub.bootstrap.verify_smtp", lambda config: None)
    monkeypatch.setattr("hub.bootstrap.verify_public_base_url", lambda base_url: None)
    monkeypatch.setattr(
        "hub.supervisor.check_runtime",
        lambda node_bin, entry: DshRuntimeInfo(
            dsh_version="0.2.2-rc.3",
            node_version="24.22.3",
            node_bin=node_bin,
            entry=entry,
            supported=True,
        ),
    )


@pytest.fixture
def bootstrap_admin_payload():
    def build(**overrides):
        payload = {
            "bootstrap_token": os.environ["HUB_BOOTSTRAP_TOKEN"],
            "username": "admin",
            "display_name": "Admin",
            "password": "correct-horse-123",
            "smtp_host": "smtp.example.com",
            "smtp_port": 587,
            "smtp_username": "mailer@example.com",
            "smtp_password": "smtp-auth-code-123",
            "smtp_from": "mailer@example.com",
            "smtp_starttls": True,
            "smtp_ssl": False,
        }
        payload.update(overrides)
        return payload

    return build


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def make_user():
    def factory(username="admin", password="correct-horse-123", role="admin"):
        with SessionLocal() as db:
            user = User(
                username=username,
                display_name=username,
                password_hash=hash_password(password),
                role=role,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            return user

    return factory


@pytest.fixture
def login(client):
    def factory(username="admin", password="correct-horse-123"):
        response = client.post(
            "/api/v1/auth/login", json={"username": username, "password": password}
        )
        assert response.status_code == 200, response.text
        return response.json()

    return factory


def auth(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


@pytest.fixture
def auth_headers():
    return auth
