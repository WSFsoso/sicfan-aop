import json
import logging

from hub.config import get_settings
from hub.database import SessionLocal
from hub.observability import JsonLogFormatter
from hub.usage import record_usage


def _create_conversation(client, headers, title="Usage chat"):
    response = client.post("/api/v1/conversations", headers=headers, json={"title": title})
    assert response.status_code == 201, response.text
    return response.json()


def test_reply_records_usage_and_usage_endpoint_reports_it(
    client, make_user, login, auth_headers, monkeypatch
):
    async def fake_complete(messages, **_credentials):
        return "answer", {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}

    monkeypatch.setattr("hub.conversations.complete_chat_detailed", fake_complete)
    make_user()
    tokens = login()
    headers = auth_headers(tokens)
    conversation = _create_conversation(client, headers)
    reply = client.post(
        f"/api/v1/conversations/{conversation['id']}/reply",
        headers=headers,
        json={"content": "hi", "extra": {}},
    )
    assert reply.status_code == 200, reply.text

    usage = client.get("/api/v1/account/usage", headers=headers)
    assert usage.status_code == 200, usage.text
    body = usage.json()
    assert body["month_tokens"] == 20
    assert body["quota_tokens"] == 0
    assert body["quota_remaining"] is None
    assert body["quota_exceeded"] is False
    assert body["estimated_cost_usd"] == 0.0
    assert body["cost_alert"] is False
    assert client.get("/api/v1/account/usage").status_code == 401


def test_monthly_quota_blocks_model_calls(client, make_user, login, auth_headers, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "model_monthly_token_quota", 100)
    monkeypatch.setattr(settings, "model_price_usd_per_million", 2.0)
    monkeypatch.setattr(settings, "model_cost_alert_usd", 0.0000001)
    called = []

    async def fake_complete(messages, **_credentials):
        called.append(1)
        return "answer", {"prompt_tokens": 60, "completion_tokens": 60, "total_tokens": 120}

    monkeypatch.setattr("hub.conversations.complete_chat_detailed", fake_complete)
    make_user()
    tokens = login()
    headers = auth_headers(tokens)
    conversation = _create_conversation(client, headers)

    first = client.post(
        f"/api/v1/conversations/{conversation['id']}/reply",
        headers=headers,
        json={"content": "first", "extra": {}},
    )
    assert first.status_code == 200, first.text
    second = client.post(
        f"/api/v1/conversations/{conversation['id']}/reply",
        headers=headers,
        json={"content": "second", "extra": {}},
    )
    assert second.status_code == 429
    assert len(called) == 1

    body = client.get("/api/v1/account/usage", headers=headers).json()
    assert body["month_tokens"] == 120
    assert body["quota_tokens"] == 100
    assert body["quota_remaining"] == 0
    assert body["quota_exceeded"] is True
    assert body["quota_alert"] is True
    assert body["cost_alert"] is True
    assert body["estimated_cost_usd"] == round(120 / 1_000_000 * 2.0, 6)


def test_usage_alert_emits_structured_log(make_user, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "model_price_usd_per_million", 1_000_000.0)
    monkeypatch.setattr(settings, "model_cost_alert_usd", 0.5)
    user = make_user()
    logger = logging.getLogger("aop.access")
    records = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = Capture()
    logger.addHandler(handler)
    try:
        with SessionLocal() as db:
            record_usage(
                db,
                settings,
                user.id,
                kind="test",
                model="deepseek-chat",
                usage={"prompt_tokens": 1, "completion_tokens": 0, "total_tokens": 1},
            )
            db.commit()
    finally:
        logger.removeHandler(handler)
    payloads = [
        json.loads(JsonLogFormatter().format(record)) for record in records
    ]
    alerts = [payload for payload in payloads if payload.get("event") == "model.usage_alert"]
    assert len(alerts) == 1
    assert alerts[0]["month_tokens"] == 1
    assert alerts[0]["cost_threshold_usd"] == 0.5
    assert "user_hash" in alerts[0]
    assert "user_id" not in alerts[0]


def test_reply_resolves_admin_default_then_personal_key(
    client, make_user, login, auth_headers, monkeypatch
):
    captured = []

    async def fake_complete(messages, **credentials):
        captured.append(credentials)
        return "ok", {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}

    monkeypatch.setattr("hub.conversations.complete_chat_detailed", fake_complete)
    make_user()
    admin = auth_headers(login())
    member = make_user(username="member", role="member")
    member_headers = auth_headers(login(username="member"))

    default = client.put(
        "/api/v1/admin/model-default",
        headers=admin,
        json={
            "api_key": "sk-admin-default-1234567890",
            "base_url": "https://api.deepseek.com",
            "clear_key": False,
        },
    )
    assert default.status_code == 200, default.text
    assert default.json()["key_configured"] is True

    conversation = client.post(
        "/api/v1/conversations", headers=member_headers, json={"title": "Provider"}
    ).json()
    reply = client.post(
        f"/api/v1/conversations/{conversation['id']}/reply",
        headers=member_headers,
        json={"content": "hi", "extra": {}},
    )
    assert reply.status_code == 200, reply.text
    assert captured[-1]["api_key"] == "sk-admin-default-1234567890"
    assert captured[-1]["base_url"] == "https://api.deepseek.com"

    from hub.config import get_settings
    from hub.database import SessionLocal
    from hub.model_credentials import clear_personal_key, set_personal_key

    with SessionLocal() as db:
        set_personal_key(get_settings(), member, "sk-personal-1234567890", db)
    reply = client.post(
        f"/api/v1/conversations/{conversation['id']}/reply",
        headers=member_headers,
        json={"content": "again", "extra": {}},
    )
    assert reply.status_code == 200, reply.text
    assert captured[-1]["api_key"] == "sk-personal-1234567890"
    with SessionLocal() as db:
        clear_personal_key(get_settings(), member, db)
