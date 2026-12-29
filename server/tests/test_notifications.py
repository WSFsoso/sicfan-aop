import smtplib

import httpx
import pytest
from sqlalchemy import select

from hub import email as email_module
from hub import system_settings as system_settings_module
from hub.config import get_settings
from hub.email import EmailDeliveryError, SmtpConfig, verify_smtp
from hub.models import Notification, User
from hub.system_settings import (
    SystemSettingsError,
    normalize_public_base_url,
    verify_public_base_url,
)


def _login_headers(client, login, username="admin", password="correct-horse-123"):
    tokens = login(username=username, password=password)
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def test_bootstrap_requires_smtp_fields(client, bootstrap_admin_payload):
    payload = bootstrap_admin_payload()
    del payload["smtp_host"]
    response = client.post("/api/v1/bootstrap/admin", json=payload)
    assert response.status_code == 422
    missing_password = bootstrap_admin_payload()
    del missing_password["smtp_password"]
    response = client.post("/api/v1/bootstrap/admin", json=missing_password)
    assert response.status_code == 422
    assert client.get("/api/v1/bootstrap/status").json()["initialized"] is False


def test_bootstrap_rejects_invalid_smtp_without_creating_admin(
    client, bootstrap_admin_payload, monkeypatch
):
    def fail(config):
        raise EmailDeliveryError("SMTP 认证失败，请检查邮箱账号与授权码")

    monkeypatch.setattr("hub.bootstrap.verify_smtp", fail)
    response = client.post("/api/v1/bootstrap/admin", json=bootstrap_admin_payload())
    assert response.status_code == 400
    assert "SMTP 验证失败" in response.json()["detail"]
    status = client.get("/api/v1/bootstrap/status").json()
    assert status["initialized"] is False
    assert status["admin_exists"] is False


def test_bootstrap_rejects_unreachable_public_domain(
    client, bootstrap_admin_payload, monkeypatch
):
    checked = []
    monkeypatch.setattr("hub.bootstrap.verify_smtp", lambda config: None)

    def fail(base_url):
        checked.append(base_url)
        raise SystemSettingsError(
            "域名回源检测失败：/api/v1/bootstrap/status 返回 HTTP 502"
        )

    monkeypatch.setattr("hub.bootstrap.verify_public_base_url", fail)
    response = client.post(
        "/api/v1/bootstrap/admin",
        json=bootstrap_admin_payload(public_base_url="hub.example.com"),
    )
    assert response.status_code == 400
    assert "公网域名验证失败" in response.json()["detail"]
    assert checked == ["https://hub.example.com"]
    assert client.get("/api/v1/bootstrap/status").json()["admin_exists"] is False


def test_bootstrap_persists_verified_smtp_and_domain(
    client, bootstrap_admin_payload, monkeypatch
):
    calls = []
    monkeypatch.setattr("hub.bootstrap.verify_smtp", lambda config: calls.append(config))
    monkeypatch.setattr(
        "hub.bootstrap.verify_public_base_url", lambda base_url: calls.append(base_url)
    )
    created = client.post(
        "/api/v1/bootstrap/admin",
        json=bootstrap_admin_payload(
            email="admin@example.com", public_base_url="https://Hub.Example.com/"
        ),
    )
    assert created.status_code == 201, created.text
    tokens = created.json()
    config = calls[0]
    assert isinstance(config, SmtpConfig)
    assert (
        config.host,
        config.port,
        config.username,
        config.password,
        config.from_addr,
    ) == (
        "smtp.example.com",
        587,
        "mailer@example.com",
        "smtp-auth-code-123",
        "mailer@example.com",
    )
    assert calls[1] == "https://hub.example.com"
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    settings = client.get(
        "/api/v1/admin/notifications/settings", headers=headers
    )
    assert settings.status_code == 200, settings.text
    data = settings.json()
    assert data["smtp"]["configured"] is True
    assert data["smtp"]["source"] == "database"
    assert data["smtp"]["verified_at"]
    assert "password" not in data["smtp"]
    assert "smtp-auth-code-123" not in settings.text
    assert data["public_base_url"] == "https://hub.example.com"
    assert data["public_base_url_verified_at"]
    assert data["notifications_enabled"] is True
    assert data["link_candidates"][0]["kind"] == "public"
    assert data["link_candidates"][0]["url"] == "https://hub.example.com"

    notes = client.get("/api/v1/notifications", headers=headers).json()
    assert any(
        item["kind"] == "system" and item["subject"] == "系统初始化完成"
        for item in notes["items"]
    )

    sent = []
    monkeypatch.setattr(
        "hub.notifications.send_email",
        lambda to, subject, body, html_body=None, config=None: sent.append(
            (to, subject, body, config)
        ),
    )
    invite = client.post(
        "/api/v1/admin/invites", headers=headers, json={"email": "new@example.com"}
    )
    assert invite.status_code == 201, invite.text
    payload = invite.json()
    assert payload["invite_url"].startswith("https://hub.example.com/web/?invite=")
    assert payload["email_sent"] is True
    assert sent and sent[0][3].host == "smtp.example.com"
    assert "https://hub.example.com/web/?invite=" in sent[0][2]


def test_admin_updates_smtp_and_public_domain(client, make_user, login, monkeypatch):
    make_user(username="admin", password="correct-horse-123")
    headers = _login_headers(client, login)
    verified = []
    monkeypatch.setattr(
        "hub.notifications.verify_smtp", lambda config: verified.append(config)
    )
    body = {
        "smtp_host": "smtp.qq.com",
        "smtp_port": 465,
        "smtp_username": "sender@qq.com",
        "smtp_password": "auth-code-1",
        "smtp_from": "sender@qq.com",
        "smtp_starttls": False,
        "smtp_ssl": True,
    }
    response = client.put(
        "/api/v1/admin/notifications/smtp", headers=headers, json=body
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["smtp"]["source"] == "database"
    assert data["smtp"]["host"] == "smtp.qq.com"
    assert data["smtp"]["port"] == 465
    assert data["smtp"]["ssl"] is True
    assert data["smtp"]["password_configured"] is True
    assert verified[0].password == "auth-code-1"

    keep = client.put(
        "/api/v1/admin/notifications/smtp",
        headers=headers,
        json={**body, "smtp_host": "smtp.exmail.qq.com", "smtp_password": ""},
    )
    assert keep.status_code == 200, keep.text
    assert verified[-1].host == "smtp.exmail.qq.com"
    assert verified[-1].password == "auth-code-1"

    def fail_smtp(config):
        raise EmailDeliveryError("SMTP 认证失败，请检查邮箱账号与授权码")

    monkeypatch.setattr("hub.notifications.verify_smtp", fail_smtp)
    bad = client.put(
        "/api/v1/admin/notifications/smtp",
        headers=headers,
        json={**body, "smtp_host": "smtp.bad.example.com", "smtp_password": "new"},
    )
    assert bad.status_code == 400
    assert "SMTP 验证失败" in bad.json()["detail"]
    settings = client.get(
        "/api/v1/admin/notifications/settings", headers=headers
    ).json()
    assert settings["smtp"]["host"] == "smtp.exmail.qq.com"

    def fail_domain(base_url):
        raise SystemSettingsError("域名回源响应不符合本系统特征，已拒绝该域名")

    monkeypatch.setattr("hub.notifications.verify_public_base_url", fail_domain)
    bad_domain = client.put(
        "/api/v1/admin/notifications/public-base-url",
        headers=headers,
        json={"public_base_url": "https://hub.example.com"},
    )
    assert bad_domain.status_code == 400
    assert (
        client.get("/api/v1/admin/notifications/settings", headers=headers).json()[
            "public_base_url"
        ]
        is None
    )
    invalid = client.put(
        "/api/v1/admin/notifications/public-base-url",
        headers=headers,
        json={"public_base_url": "http://hub.example.com"},
    )
    assert invalid.status_code == 400

    seen = []
    monkeypatch.setattr(
        "hub.notifications.verify_public_base_url", lambda base_url: seen.append(base_url)
    )
    ok = client.put(
        "/api/v1/admin/notifications/public-base-url",
        headers=headers,
        json={"public_base_url": "hub.example.com/"},
    )
    assert ok.status_code == 200, ok.text
    assert seen == ["https://hub.example.com"]
    assert ok.json()["public_base_url"] == "https://hub.example.com"
    assert ok.json()["public_base_url_verified_at"]

    member = client.post(
        "/api/v1/admin/invites",
        headers=headers,
        json={"email": "member@example.com"},
    )
    assert member.status_code == 201
    assert member.json()["invite_url"].startswith("https://hub.example.com/web/")
    client.post(
        "/api/v1/admin/invites",
        headers=headers,
        json={"email": "other@example.com"},
    )
    users = client.get("/api/v1/admin/users", headers=headers).json()
    admin = next(item for item in users if item["role"] == "admin")
    recovery = client.post(
        f"/api/v1/admin/users/{admin['id']}/password-reset", headers=headers
    )
    assert recovery.status_code == 200, recovery.text
    assert recovery.json()["url"].startswith("https://hub.example.com/web/?reset=")

    cleared = client.put(
        "/api/v1/admin/notifications/public-base-url",
        headers=headers,
        json={"public_base_url": ""},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["public_base_url"] is None
    cleared_invite = client.post(
        "/api/v1/admin/invites",
        headers=headers,
        json={"email": "cleared@example.com"},
    )
    assert cleared_invite.status_code == 201
    assert cleared_invite.json()["invite_url"].startswith("http://testserver/web/")


def test_notification_center_scopes_records_by_user(
    client, make_user, login, monkeypatch
):
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.example.com")
    monkeypatch.setattr(get_settings(), "smtp_from", "hub@example.com")
    sent = []
    monkeypatch.setattr(
        "hub.notifications.send_email",
        lambda recipient, subject, body, html_body=None, config=None: sent.append(
            (recipient, subject, body)
        ),
    )
    make_user(username="admin", role="admin")
    admin_tokens = login(username="admin")
    admin_headers = {"Authorization": f"Bearer {admin_tokens['access_token']}"}
    for username, email in (("alice", "alice@example.com"), ("bob", "bob@example.com")):
        created = client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={
                "username": username,
                "display_name": username.title(),
                "email": email,
                "password": "member-password-123",
                "role": "member",
            },
        )
        assert created.status_code == 201, created.text

    response = client.post(
        "/api/v1/auth/password/forgot", json={"email": "alice@example.com"}
    )
    assert response.status_code == 202
    assert sent and sent[0][0] == "alice@example.com"

    alice_headers = _login_headers(
        client, login, username="alice", password="member-password-123"
    )
    alice_items = client.get("/api/v1/notifications", headers=alice_headers).json()[
        "items"
    ]
    assert [item["kind"] for item in alice_items] == ["password_reset"]
    assert alice_items[0]["email_status"] == "sent"

    bob_headers = _login_headers(
        client, login, username="bob", password="member-password-123"
    )
    assert client.get("/api/v1/notifications", headers=bob_headers).json()["items"] == []

    admin_items = client.get("/api/v1/notifications", headers=admin_headers).json()[
        "items"
    ]
    assert any(item["kind"] == "password_reset" for item in admin_items)
    assert client.get("/api/v1/notifications").status_code == 401
    assert (
        client.get("/api/v1/admin/notifications/settings", headers=bob_headers).status_code
        == 403
    )
    assert (
        client.put(
            "/api/v1/admin/notifications/public-base-url",
            headers=bob_headers,
            json={"public_base_url": ""},
        ).status_code
        == 403
    )


def test_invite_without_smtp_records_skipped_notification(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    tokens = login(username="admin")
    headers = auth_headers(tokens)
    created = client.post(
        "/api/v1/admin/invites",
        headers=headers,
        json={"email": "invited@example.com"},
    )
    assert created.status_code == 201, created.text
    data = created.json()
    assert data["email_sent"] is False
    assert data["invite_url"] == f"http://testserver{data['invite_path']}"
    items = client.get("/api/v1/notifications", headers=headers).json()["items"]
    record = next(item for item in items if item["kind"] == "invite")
    assert record["email_status"] == "skipped"
    assert record["email_error"] == "SMTP 未配置"
    assert record["recipient"] == "invited@example.com"


def test_frozen_user_can_still_read_notifications(client, make_user, login):
    from hub.database import SessionLocal

    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    tokens = login(username="member")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    with SessionLocal() as db:
        row = db.scalar(select(User).where(User.username == "member"))
        row.account_state = "frozen"
        db.commit()
    response = client.get("/api/v1/notifications", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "total": 0}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("hub.example.com", "https://hub.example.com"),
        ("https://Hub.Example.com/", "https://hub.example.com"),
        ("https://hub.example.com:8443", "https://hub.example.com:8443"),
        ("https://hub.example.com:443/", "https://hub.example.com"),
    ],
)
def test_normalize_public_base_url_accepts(value, expected):
    assert normalize_public_base_url(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "http://hub.example.com",
        "https://localhost",
        "https://127.0.0.1",
        "https://10.0.0.8",
        "https://hub.example.com/path",
        "https://user:pass@hub.example.com",
        "https://hub.example.com?x=1",
        "not a domain",
        "https://singlelabel",
    ],
)
def test_normalize_public_base_url_rejects(value):
    with pytest.raises(SystemSettingsError):
        normalize_public_base_url(value)


class _FakeResponse:
    def __init__(self, status_code, data=None, invalid_json=False):
        self.status_code = status_code
        self._data = data
        self._invalid_json = invalid_json

    def json(self):
        if self._invalid_json:
            raise ValueError("not json")
        return self._data


class _FakeHttpClient:
    def __init__(self, response=None, error=None, holder=None, kwargs=None):
        self.response = response
        self.error = error
        self.holder = holder
        self.kwargs = kwargs or {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url):
        self.holder["url"] = url
        self.holder["client_kwargs"] = self.kwargs
        if self.error is not None:
            raise self.error
        return self.response


def _patch_http(monkeypatch, response=None, error=None):
    holder = {}

    def factory(*args, **kwargs):
        return _FakeHttpClient(response, error, holder, kwargs)

    monkeypatch.setattr(system_settings_module.httpx, "Client", factory)
    monkeypatch.setattr(system_settings_module, "_assert_public_host", lambda host: None)
    return holder


def test_verify_public_base_url_accepts_this_system(monkeypatch):
    payload = {
        "initialized": True,
        "admin_exists": True,
        "bootstrap_token_required": False,
        "bootstrap_token_configured": True,
        "state": "ACTIVE",
        "user_access_allowed": False,
    }
    holder = _patch_http(monkeypatch, response=_FakeResponse(200, payload))
    verify_public_base_url("https://hub.example.com")
    assert holder["url"] == "https://hub.example.com/api/v1/bootstrap/status"
    assert holder["client_kwargs"]["follow_redirects"] is False


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (_FakeResponse(502, {}), None),
        (_FakeResponse(200, {"status": "ok"}), None),
        (_FakeResponse(200, invalid_json=True), None),
        (None, httpx.ConnectError("boom")),
    ],
)
def test_verify_public_base_url_rejects_invalid_targets(monkeypatch, response, error):
    _patch_http(monkeypatch, response=response, error=error)
    with pytest.raises(SystemSettingsError):
        verify_public_base_url("https://hub.example.com")


def test_verify_smtp_performs_tls_and_login(monkeypatch):
    events = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=15):
            events.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def ehlo(self):
            events.append(("ehlo",))

        def starttls(self, context=None):
            events.append(("starttls", context is not None))

        def login(self, username, password):
            events.append(("login", username, password))

    monkeypatch.setattr(email_module.smtplib, "SMTP", FakeSMTP)
    verify_smtp(
        SmtpConfig(
            host="smtp.example.com",
            port=587,
            username="u@example.com",
            password="secret",
            from_addr="u@example.com",
            starttls=True,
            ssl_mode=False,
        )
    )
    assert events[0] == ("connect", "smtp.example.com", 587)
    assert events[1] == ("ehlo",)
    assert ("starttls", True) in events
    assert ("login", "u@example.com", "secret") in events


def test_verify_smtp_uses_ssl_context(monkeypatch):
    events = []

    class FakeSSL:
        def __init__(self, host, port, timeout=15, context=None):
            events.append(("ssl", host, port, context is not None))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def ehlo(self):
            events.append(("ehlo",))

        def login(self, username, password):
            events.append(("login", username, password))

    monkeypatch.setattr(email_module.smtplib, "SMTP_SSL", FakeSSL)
    verify_smtp(
        SmtpConfig(
            host="smtp.example.com",
            port=465,
            username="u@example.com",
            password="secret",
            from_addr="u@example.com",
            starttls=True,
            ssl_mode=True,
        )
    )
    assert events[0] == ("ssl", "smtp.example.com", 465, True)
    assert ("login", "u@example.com", "secret") in events


def test_verify_smtp_maps_auth_failure(monkeypatch):
    class FailingSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def ehlo(self):
            pass

        def starttls(self, context=None):
            pass

        def login(self, username, password):
            raise smtplib.SMTPAuthenticationError(535, b"bad auth")

    monkeypatch.setattr(email_module.smtplib, "SMTP", FailingSMTP)
    with pytest.raises(EmailDeliveryError, match="SMTP 认证失败"):
        verify_smtp(
            SmtpConfig(
                host="smtp.example.com",
                port=587,
                username="u@example.com",
                password="bad",
                from_addr="u@example.com",
            )
        )
