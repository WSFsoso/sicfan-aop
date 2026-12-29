from sqlalchemy import select

from hub.config import get_settings
from hub.database import SessionLocal
from hub.models import User, WorkspaceInstance


def test_invite_registration_auto_provisions_real_workspace(
    client, make_user, login, auth_headers, monkeypatch
):
    monkeypatch.setattr(
        get_settings(), "workspace_public_base_url", "http://desk.example.test:3181"
    )
    make_user()
    admin_tokens = login()
    created = client.post(
        "/api/v1/admin/invites",
        headers=auth_headers(admin_tokens),
        json={"email": "auto-invited@contoso.com", "expires_hours": 24},
    )
    assert created.status_code == 201, created.text
    invite = created.json()
    registered = client.post(
        "/api/v1/auth/register",
        json={
            "invite_token": invite["token"],
            "username": "auto-invited",
            "display_name": "Auto Invited",
            "password": "auto-invited-password-123",
        },
    )
    assert registered.status_code == 201, registered.text
    tokens = registered.json()
    workspace = client.get("/api/v1/workspace", headers=auth_headers(tokens))
    assert workspace.status_code == 200
    assert workspace.json()["dsh_web_url"] == "http://auto-invited.desk.example.test:3181/"
    assert workspace.json()["dsh_web_configured"] is True
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "auto-invited"))
        instance = db.scalar(
            select(WorkspaceInstance).where(WorkspaceInstance.user_id == user.id)
        )
        assert instance is not None
        assert instance.public_url == "http://auto-invited.desk.example.test:3181/"
        assert instance.host == "auto-invited.desk.example.test:3181"
        assert instance.slug == "auto-invited"
        assert instance.status == "stopped"
        assert instance.desired_state == "stopped"


def test_admin_created_user_auto_provisions_workspace_without_explicit_port(
    client, make_user, login, auth_headers, monkeypatch
):
    monkeypatch.setattr(get_settings(), "workspace_public_base_url", "https://desk.example.test")
    make_user()
    admin_tokens = login()
    created = client.post(
        "/api/v1/users",
        headers=auth_headers(admin_tokens),
        json={
            "username": "created-user",
            "display_name": "Created User",
            "email": "created-user@contoso.com",
            "password": "created-user-password-123",
        },
    )
    assert created.status_code == 201, created.text
    tokens = login(username="created-user", password="created-user-password-123")
    workspace = client.get("/api/v1/workspace", headers=auth_headers(tokens))
    assert workspace.status_code == 200
    assert workspace.json()["dsh_web_url"] == "https://created-user.desk.example.test/"


def test_auto_provision_is_skipped_for_non_dns_username(
    client, make_user, login, auth_headers, monkeypatch
):
    monkeypatch.setattr(
        get_settings(), "workspace_public_base_url", "http://desk.example.test:3181"
    )
    make_user()
    admin_tokens = login()
    created = client.post(
        "/api/v1/users",
        headers=auth_headers(admin_tokens),
        json={
            "username": "odd_user",
            "display_name": "Odd User",
            "password": "odd-user-password-123",
        },
    )
    assert created.status_code == 201, created.text
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "odd_user"))
        assert user.dsh_web_url is None
        assert (
            db.scalar(select(WorkspaceInstance).where(WorkspaceInstance.user_id == user.id))
            is None
        )


def test_port_direct_mode_allocates_one_port_per_user_without_dns(
    client, make_user, login, auth_headers, monkeypatch
):
    monkeypatch.setattr(
        get_settings(), "workspace_public_base_url", "http://100.64.0.5:3181"
    )
    monkeypatch.setattr(get_settings(), "workspace_port_base", 4120)
    monkeypatch.setattr(get_settings(), "workspace_port_span", 8)
    make_user()
    admin_tokens = login()
    created = []
    for username in ("port-one", "port_two"):
        response = client.post(
            "/api/v1/users",
            headers=auth_headers(admin_tokens),
            json={
                "username": username,
                "display_name": username,
                "password": "port-mode-password-123",
            },
        )
        assert response.status_code == 201, response.text
        created.append(username)

    with SessionLocal() as db:
        first = db.scalar(select(WorkspaceInstance).where(WorkspaceInstance.slug == "port-one"))
        second = db.scalar(select(WorkspaceInstance).where(WorkspaceInstance.slug == "port_two"))
        assert first is not None and second is not None
        assert first.gateway_port == 4120
        assert second.gateway_port == 4121
        assert first.public_url == "http://100.64.0.5:4120/"
        assert first.host == "100.64.0.5:4120"
        assert first.host != second.host
        assert first.status == "stopped" and first.desired_state == "stopped"

    tokens = login(username="port-one", password="port-mode-password-123")
    workspace = client.get("/api/v1/workspace", headers=auth_headers(tokens))
    assert workspace.status_code == 200
    assert workspace.json()["dsh_web_url"] == "http://100.64.0.5:4120/"
