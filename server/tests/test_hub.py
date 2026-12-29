import pytest
from starlette.websockets import WebSocketDisconnect


def test_health_readiness_and_auth_boundary(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").json() == {"status": "ready"}
    uninitialized = client.get("/api/v1/users")
    assert uninitialized.status_code == 503
    assert uninitialized.json()["detail"] == "setup_required"


def test_admin_creates_member_and_refresh_rotation(client, make_user, login, auth_headers):
    make_user()
    tokens = login()
    created = client.post(
        "/api/v1/users",
        headers=auth_headers(tokens),
        json={
            "username": "member",
            "display_name": "Member",
            "password": "member-password-123",
            "role": "member",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["role"] == "member"
    refreshed = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert refreshed.status_code == 200
    reused = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert reused.status_code == 401
    logged_out = client.post(
        "/api/v1/auth/logout",
        headers=auth_headers(refreshed.json()),
        json={"refresh_token": refreshed.json()["refresh_token"]},
    )
    assert logged_out.status_code == 204


def test_private_and_shared_conversations(client, make_user, login, auth_headers):
    make_user()
    make_user(username="member", role="member")
    admin_tokens = login()
    member_tokens = login(username="member")
    private = client.post(
        "/api/v1/conversations",
        headers=auth_headers(admin_tokens),
        json={"title": "Private", "shared": False},
    ).json()
    assert client.get(
        f"/api/v1/conversations/{private['id']}", headers=auth_headers(member_tokens)
    ).status_code == 404
    shared = client.post(
        "/api/v1/conversations",
        headers=auth_headers(admin_tokens),
        json={"title": "Shared", "shared": True},
    ).json()
    response = client.post(
        f"/api/v1/conversations/{shared['id']}/messages",
        headers=auth_headers(member_tokens),
        json={"content": "A requirement from another user", "extra": {}},
    )
    assert response.status_code == 201, response.text
    messages = client.get(
        f"/api/v1/conversations/{shared['id']}/messages", headers=auth_headers(admin_tokens)
    ).json()
    assert [message["content"] for message in messages] == ["A requirement from another user"]
    events = client.get("/api/v1/events", headers=auth_headers(admin_tokens)).json()
    assert any(event["type"] == "message.created" for event in events)


def test_device_task_lifecycle_and_idempotency(client, make_user, login, auth_headers):
    make_user()
    tokens = login()
    device_response = client.post(
        "/api/v1/devices",
        headers=auth_headers(tokens),
        json={"name": "Workstation", "platform": "linux", "capabilities": ["dsh.run"]},
    )
    assert device_response.status_code == 201
    device = device_response.json()
    assert device["device_key"].startswith("dsh_device_")
    task_request = {
        "device_id": device["id"],
        "kind": "dsh.run",
        "payload": {"prompt": "Inspect the terminal project"},
    }
    first = client.post(
        "/api/v1/tasks",
        headers={**auth_headers(tokens), "Idempotency-Key": "request-1"},
        json=task_request,
    )
    second = client.post(
        "/api/v1/tasks",
        headers={**auth_headers(tokens), "Idempotency-Key": "request-1"},
        json=task_request,
    )
    assert first.status_code == 201
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    mismatched = client.post(
        "/api/v1/tasks",
        headers={**auth_headers(tokens), "Idempotency-Key": "request-1"},
        json={**task_request, "payload": {"prompt": "Different content"}},
    )
    assert mismatched.status_code == 409
    task_id = first.json()["id"]
    device_headers = {"X-Device-Key": device["device_key"]}
    queued = client.get(f"/api/v1/devices/{device['id']}/tasks", headers=device_headers)
    assert [task["id"] for task in queued.json()] == [task_id]
    acknowledged = client.post(f"/api/v1/device/tasks/{task_id}/ack", headers=device_headers)
    assert acknowledged.json()["status"] == "running"
    completed = client.post(
        f"/api/v1/device/tasks/{task_id}/result",
        headers=device_headers,
        json={"status": "succeeded", "result": {"summary": "Done"}},
    )
    assert completed.status_code == 200
    assert completed.json()["result"]["summary"] == "Done"
    duplicate_same = client.post(
        f"/api/v1/device/tasks/{task_id}/result",
        headers=device_headers,
        json={"status": "succeeded", "result": {"summary": "Done"}},
    )
    assert duplicate_same.status_code == 200
    duplicate_result = client.post(
        f"/api/v1/device/tasks/{task_id}/result",
        headers=device_headers,
        json={"status": "succeeded", "result": {"summary": "Overwrite"}},
    )
    assert duplicate_result.status_code == 409
    stored = client.get(f"/api/v1/tasks/{task_id}", headers=auth_headers(tokens)).json()
    assert stored["result"]["summary"] == "Done"


def test_device_isolation_capability_check_and_cancel(client, make_user, login, auth_headers):
    make_user()
    make_user(username="member", role="member")
    admin_tokens = login()
    member_tokens = login(username="member")
    admin_device = client.post(
        "/api/v1/devices",
        headers=auth_headers(admin_tokens),
        json={"name": "A", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    member_device = client.post(
        "/api/v1/devices",
        headers=auth_headers(member_tokens),
        json={"name": "B", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    forbidden = client.post(
        "/api/v1/tasks",
        headers=auth_headers(admin_tokens),
        json={"device_id": member_device["id"], "kind": "dsh.run", "payload": {}},
    )
    assert forbidden.status_code == 404
    unsupported = client.post(
        "/api/v1/tasks",
        headers=auth_headers(admin_tokens),
        json={"device_id": admin_device["id"], "kind": "shell.exec", "payload": {}},
    )
    assert unsupported.status_code == 422
    task = client.post(
        "/api/v1/tasks",
        headers=auth_headers(admin_tokens),
        json={"device_id": admin_device["id"], "kind": "dsh.run", "payload": {}},
    ).json()
    wrong_device = client.post(
        f"/api/v1/device/tasks/{task['id']}/ack",
        headers={"X-Device-Key": member_device["device_key"]},
    )
    assert wrong_device.status_code == 404
    canceled = client.post(
        f"/api/v1/tasks/{task['id']}/cancel", headers=auth_headers(admin_tokens)
    )
    assert canceled.json()["status"] == "canceled"


def test_shared_server_worker_serves_members_and_writes_result_to_chat(
    client, make_user, login, auth_headers
):
    make_user()
    make_user(username="member", role="member")
    admin_tokens = login()
    member_tokens = login(username="member")
    denied = client.post(
        "/api/v1/devices",
        headers=auth_headers(member_tokens),
        json={
            "name": "Shared",
            "platform": "linux",
            "capabilities": ["dsh.run"],
            "shared": True,
        },
    )
    assert denied.status_code == 403
    worker = client.post(
        "/api/v1/devices",
        headers=auth_headers(admin_tokens),
        json={
            "name": "Server DSH",
            "platform": "linux",
            "capabilities": ["dsh.run"],
            "shared": True,
        },
    )
    assert worker.status_code == 201, worker.text
    worker = worker.json()
    assert worker["shared"] is True
    visible = client.get("/api/v1/devices", headers=auth_headers(member_tokens)).json()
    assert [device["id"] for device in visible] == [worker["id"]]
    conversation = client.post(
        "/api/v1/conversations",
        headers=auth_headers(admin_tokens),
        json={"title": "Plugin chat", "shared": True},
    ).json()
    task = client.post(
        "/api/v1/tasks",
        headers=auth_headers(member_tokens),
        json={
            "device_id": worker["id"],
            "conversation_id": conversation["id"],
            "kind": "dsh.run",
            "payload": {"prompt": "Use an installed plugin"},
        },
    )
    assert task.status_code == 201, task.text
    task = task.json()
    member = client.get("/api/v1/auth/me", headers=auth_headers(member_tokens)).json()
    assert task["owner_id"] == member["id"]
    device_headers = {"X-Device-Key": worker["device_key"]}
    assert client.post(
        f"/api/v1/device/tasks/{task['id']}/ack", headers=device_headers
    ).status_code == 200
    completed = client.post(
        f"/api/v1/device/tasks/{task['id']}/result",
        headers=device_headers,
        json={
            "status": "succeeded",
            "result": {"finish_reason": "completed", "dsh_session_id": "s-1"},
            "message": "Plugin-assisted answer",
        },
    )
    assert completed.status_code == 200, completed.text
    messages = client.get(
        f"/api/v1/conversations/{conversation['id']}/messages",
        headers=auth_headers(admin_tokens),
    ).json()
    assert messages[-1]["role"] == "assistant"
    assert messages[-1]["content"] == "Plugin-assisted answer"
    assert messages[-1]["extra"]["source"] == "device"
    events = client.get("/api/v1/events", headers=auth_headers(admin_tokens)).json()
    assert any(
        event["type"] == "message.created"
        and event["data"]["message_id"] == messages[-1]["id"]
        for event in events
    )


def test_web_console_admin_boundary_and_per_user_dsh_entry(
    client, make_user, login, auth_headers
):
    make_user()
    make_user(username="member", role="member")
    make_user(username="other", role="member")
    admin_tokens = login()
    member_tokens = login(username="member")
    other_tokens = login(username="other")

    root = client.get("/", follow_redirects=False)
    assert root.status_code == 307
    assert root.headers["location"] == "/web/"
    page = client.get("/web/")
    assert page.status_code == 200
    assert "<title>SicFAN</title>" in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert client.get("/openapi.json").json()["info"]["title"] == "SicFAN"

    stats = client.get("/api/v1/admin/stats", headers=auth_headers(admin_tokens))
    assert stats.status_code == 200
    assert stats.json()["users"] == 3
    assert client.get("/api/v1/admin/stats", headers=auth_headers(member_tokens)).status_code == 403
    admin_users = client.get("/api/v1/admin/users", headers=auth_headers(admin_tokens)).json()
    member = next(item for item in admin_users if item["username"] == "member")
    assert "dsh_web_url" not in member
    assert member["dsh_web_configured"] is False
    dsh_url = "https://member.contoso.com/ui/?token=startup-token"
    updated = client.patch(
        f"/api/v1/admin/users/{member['id']}/dsh-web",
        headers=auth_headers(admin_tokens),
        json={"url": dsh_url},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["dsh_web_configured"] is True
    assert "dsh_web_url" not in updated.json()
    admin_users = client.get("/api/v1/admin/users", headers=auth_headers(admin_tokens)).json()
    member = next(item for item in admin_users if item["username"] == "member")
    assert member["dsh_web_configured"] is True
    assert "dsh_web_url" not in member
    own_workspace = client.get("/api/v1/workspace", headers=auth_headers(member_tokens)).json()
    assert own_workspace == {
        "user_id": member["id"],
        "dsh_web_url": "https://member.contoso.com/",
        "dsh_web_configured": True,
    }
    other_workspace = client.get("/api/v1/workspace", headers=auth_headers(other_tokens)).json()
    assert other_workspace == {
        "user_id": other_workspace["user_id"],
        "dsh_web_url": None,
        "dsh_web_configured": False,
    }
    forbidden = client.patch(
        f"/api/v1/admin/users/{member['id']}/dsh-web",
        headers=auth_headers(member_tokens),
        json={"url": "https://evil.contoso.com/"},
    )
    assert forbidden.status_code == 403
    invalid = client.patch(
        f"/api/v1/admin/users/{member['id']}/dsh-web",
        headers=auth_headers(admin_tokens),
        json={"url": "javascript:alert(1)"},
    )
    assert invalid.status_code == 422


def test_invite_registration_is_email_bound_and_single_use(
    client, make_user, login, auth_headers
):
    make_user()
    admin_tokens = login()
    created = client.post(
        "/api/v1/admin/invites",
        headers=auth_headers(admin_tokens),
        json={"email": "invited@contoso.com", "role": "member", "expires_hours": 24},
    )
    assert created.status_code == 201, created.text
    invite = created.json()
    assert invite["email"] == "invited@contoso.com"
    assert invite["token"].startswith("dsh_invite_")
    assert invite["invite_path"].endswith(invite["token"])
    listed = client.get("/api/v1/admin/invites", headers=auth_headers(admin_tokens))
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == invite["id"]
    assert "token" not in listed.json()[0]

    registration = {
        "invite_token": invite["token"],
        "username": "invited",
        "display_name": "Invited User",
        "password": "invited-password-123",
    }
    response = client.post("/api/v1/auth/register", json=registration)
    assert response.status_code == 201, response.text
    tokens = response.json()
    me = client.get("/api/v1/auth/me", headers=auth_headers(tokens)).json()
    assert me["username"] == "invited"
    assert me["email"] == "invited@contoso.com"
    assert me["role"] == "member"
    replay = client.post("/api/v1/auth/register", json=registration)
    assert replay.status_code == 400
    assert client.post(
        "/api/v1/auth/login",
        json={"username": "invited", "password": "invited-password-123"},
    ).status_code == 200


def test_invite_email_includes_styled_html_when_smtp_enabled(
    client, make_user, login, auth_headers, monkeypatch
):
    from hub.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "smtp.contoso.com")
    monkeypatch.setattr(settings, "smtp_from", "hub@contoso.com")
    monkeypatch.setattr(settings, "public_base_url", "https://hub.contoso.com")
    captured = []

    def fake_send(recipient, subject, body, html_body=None, config=None):
        captured.append((recipient, subject, body, html_body, config))

    monkeypatch.setattr("hub.notifications.send_email", fake_send)
    make_user()
    admin_tokens = login()
    created = client.post(
        "/api/v1/admin/invites",
        headers=auth_headers(admin_tokens),
        json={"email": "invited@contoso.com", "role": "member", "expires_hours": 24},
    )
    assert created.status_code == 201, created.text
    invite = created.json()
    assert invite["email_sent"] is True
    assert invite["invite_url"] == f"https://hub.contoso.com{invite['invite_path']}"
    assert len(captured) == 1
    recipient, subject, body, html_body, _config = captured[0]
    url = f"https://hub.contoso.com{invite['invite_path']}"
    assert recipient == "invited@contoso.com"
    assert subject == "SicFAN 注册邀请"
    assert url in body
    assert html_body is not None and url in html_body
    assert "接受邀请并创建账号" in html_body
    assert "24 小时后失效" in html_body
    assert "max-width:560px" in html_body
    notifications = client.get(
        "/api/v1/notifications", headers=auth_headers(admin_tokens)
    )
    assert notifications.status_code == 200, notifications.text
    record = next(
        item for item in notifications.json()["items"] if item["kind"] == "invite"
    )
    assert record["email_status"] == "sent"
    assert record["recipient"] == "invited@contoso.com"
    assert invite["token"] not in record["body"]


def test_send_email_includes_html_alternative(monkeypatch):
    from hub import email as email_module
    from hub.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_port", 465)
    monkeypatch.setattr(settings, "smtp_from", "AOP Hub <aop@example.com>")
    monkeypatch.setattr(settings, "smtp_ssl", True)
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=15, context=None):
            sent["endpoint"] = (host, port)
            sent["context"] = context

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def ehlo(self):
            pass

        def send_message(self, message):
            sent["message"] = message

    monkeypatch.setattr(email_module.smtplib, "SMTP_SSL", FakeSMTP)
    email_module.send_email(
        "to@example.com", "Hello", "plain body", html_body="<p>html body</p>"
    )
    message = sent["message"]
    assert sent["endpoint"] == ("smtp.example.com", 465)
    assert message.get_content_type() == "multipart/alternative"
    assert [part.get_content_type() for part in message.iter_parts()] == [
        "text/plain",
        "text/html",
    ]
    html_part = message.get_body(preferencelist=("html",))
    assert html_part is not None and "<p>html body</p>" in html_part.get_content()


def test_password_reset_invalidates_existing_access_and_refresh_tokens(
    client, make_user, login, auth_headers
):
    make_user()
    admin_tokens = login()
    created = client.post(
        "/api/v1/users",
        headers=auth_headers(admin_tokens),
        json={
            "username": "recover",
            "display_name": "Recover User",
            "email": "recover@contoso.com",
            "password": "old-password-123",
            "role": "member",
        },
    )
    assert created.status_code == 201, created.text
    member = created.json()
    member_tokens = login(username="recover", password="old-password-123")
    recovery = client.post(
        f"/api/v1/admin/users/{member['id']}/password-reset",
        headers=auth_headers(admin_tokens),
    )
    assert recovery.status_code == 200, recovery.text
    reset_token = recovery.json()["token"]
    reset = client.post(
        "/api/v1/auth/password/reset",
        json={"token": reset_token, "new_password": "new-password-456"},
    )
    assert reset.status_code == 204
    assert client.get("/api/v1/auth/me", headers=auth_headers(member_tokens)).status_code == 401
    assert client.post(
        "/api/v1/auth/refresh", json={"refresh_token": member_tokens["refresh_token"]}
    ).status_code == 401
    assert client.post(
        "/api/v1/auth/login",
        json={"username": "recover", "password": "old-password-123"},
    ).status_code == 401
    assert client.post(
        "/api/v1/auth/login",
        json={"username": "recover", "password": "new-password-456"},
    ).status_code == 200
    replay = client.post(
        "/api/v1/auth/password/reset",
        json={"token": reset_token, "new_password": "another-password-789"},
    )
    assert replay.status_code == 400

    from datetime import datetime, timedelta, timezone

    from sqlalchemy import select

    from hub.database import SessionLocal
    from hub.models import PasswordResetToken
    from hub.security import hash_token

    expired_token = client.post(
        f"/api/v1/admin/users/{member['id']}/password-reset",
        headers=auth_headers(admin_tokens),
    ).json()["token"]
    with SessionLocal() as db:
        stored = db.scalar(
            select(PasswordResetToken).where(
                PasswordResetToken.token_hash == hash_token(expired_token)
            )
        )
        stored.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    expired = client.post(
        "/api/v1/auth/password/reset",
        json={"token": expired_token, "new_password": "expired-password-789"},
    )
    assert expired.status_code == 400


def test_forgot_password_delivers_one_time_reset_when_smtp_is_enabled(
    client, make_user, login, auth_headers, monkeypatch
):
    from hub.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "smtp.contoso.com")
    monkeypatch.setattr(settings, "smtp_from", "hub@contoso.com")
    monkeypatch.setattr(settings, "public_base_url", "https://hub.contoso.com")
    delivered = []

    def fake_send(recipient, subject, body, html_body=None, config=None):
        delivered.append((recipient, subject, body))

    monkeypatch.setattr("hub.notifications.send_email", fake_send)
    make_user()
    admin_tokens = login()
    client.post(
        "/api/v1/users",
        headers=auth_headers(admin_tokens),
        json={
            "username": "mailuser",
            "display_name": "Mail User",
            "email": "mail@contoso.com",
            "password": "mail-password-123",
            "role": "member",
        },
    )
    response = client.post(
        "/api/v1/auth/password/forgot", json={"email": "mail@contoso.com"}
    )
    assert response.status_code == 202
    assert response.json() == {"status": "accepted"}
    assert delivered and delivered[0][0] == "mail@contoso.com"
    assert delivered[0][1] == "SicFAN 密码重置"
    import re

    match = re.search(r"reset=([A-Za-z0-9_\-]+)", delivered[0][2])
    assert match, delivered[0][2]
    reset_token = match.group(1)
    notifications = client.get(
        "/api/v1/notifications", headers=auth_headers(admin_tokens)
    ).json()
    reset_record = next(
        item for item in notifications["items"] if item["kind"] == "password_reset"
    )
    assert reset_record["email_status"] == "sent"
    assert reset_record["recipient"] == "mail@contoso.com"
    assert reset_token not in reset_record["body"]
    reset = client.post(
        "/api/v1/auth/password/reset",
        json={"token": reset_token, "new_password": "mail-password-456"},
    )
    assert reset.status_code == 204
    unknown = client.post(
        "/api/v1/auth/password/forgot", json={"email": "missing@contoso.com"}
    )
    assert unknown.status_code == 202
    assert unknown.json() == {"status": "accepted"}


def test_device_websocket_ping_and_auth(client, make_user, login, auth_headers):
    make_user()
    tokens = login()
    device = client.post(
        "/api/v1/devices",
        headers=auth_headers(tokens),
        json={"name": "WS", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    with pytest.raises(WebSocketDisconnect) as invalid:
        with client.websocket_connect(f"/api/v1/ws/devices/{device['id']}"):
            pass
    assert invalid.value.code == 4401
    with client.websocket_connect(
        f"/api/v1/ws/devices/{device['id']}", headers={"X-Device-Key": device["device_key"]}
    ) as socket:
        assert socket.receive_json()["type"] == "sync.required"
        socket.send_text('{"type":"ping"}')
        assert socket.receive_json()["type"] == "pong"


def test_model_reply_is_persisted_without_exposing_key(
    client, make_user, login, auth_headers, monkeypatch
):
    async def fake_complete(messages, **_credentials):
        assert messages[-1]["content"] == "Hello"
        return "Persisted answer", {
            "prompt_tokens": 3,
            "completion_tokens": 2,
            "total_tokens": 5,
        }

    monkeypatch.setattr("hub.conversations.complete_chat_detailed", fake_complete)
    make_user()
    tokens = login()
    conversation = client.post(
        "/api/v1/conversations", headers=auth_headers(tokens), json={"title": "Chat"}
    ).json()
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/reply",
        headers=auth_headers(tokens),
        json={"content": "Hello", "extra": {}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["assistant_message"]["content"] == "Persisted answer"
    messages = client.get(
        f"/api/v1/conversations/{conversation['id']}/messages", headers=auth_headers(tokens)
    ).json()
    assert [message["role"] for message in messages] == ["user", "assistant"]
