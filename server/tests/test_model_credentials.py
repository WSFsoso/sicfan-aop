import os
from pathlib import Path

import yaml

from hub.config import get_settings

KEY = "sk-personal-test-key-1234567890"


def test_personal_model_credential_is_written_to_dsh_home(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    tokens = login(username="member")
    assert client.get("/api/v1/workspace/model-credential").status_code == 401
    response = client.get("/api/v1/workspace/model-credential", headers=auth_headers(tokens))
    assert response.status_code == 200
    assert response.json()["source"] == "none"
    assert response.json()["writable"] is True

    saved = client.put(
        "/api/v1/workspace/model-credential",
        headers=auth_headers(tokens),
        json={"api_key": KEY},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["source"] == "personal"
    assert KEY not in saved.text

    path = Path(get_settings().dsh_home_root) / "member" / ".credentials.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert document["version"] == 1
    assert document["refs"]["DEEPSEEK_API_KEY"] == KEY
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600

    # A credential update must not discard unrelated DSH plugin records.
    document["records"] = {"demo/plugin": {"kind": "api-key", "env": {"TOKEN": "x"}}}
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    rotated = "sk-rotated-personal-key-1234567890"
    updated = client.put(
        "/api/v1/workspace/model-credential",
        headers=auth_headers(tokens),
        json={"api_key": rotated},
    )
    assert updated.status_code == 200
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert document["refs"]["DEEPSEEK_API_KEY"] == rotated
    assert document["records"]["demo/plugin"]["env"]["TOKEN"] == "x"

    cleared = client.delete(
        "/api/v1/workspace/model-credential", headers=auth_headers(tokens)
    )
    assert cleared.status_code == 200
    assert cleared.json()["source"] == "none"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert "DEEPSEEK_API_KEY" not in document["refs"]
    assert document["records"]["demo/plugin"]["kind"] == "api-key"


def test_admin_default_scheme_is_encrypted_and_users_can_override(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    admin_tokens = login(username="admin")
    member_tokens = login(username="member")
    default_key = "sk-admin-default-key-1234567890"

    forbidden = client.put(
        "/api/v1/admin/model-default",
        headers=auth_headers(member_tokens),
        json={"api_key": default_key, "base_url": "https://gateway.example.com/v1"},
    )
    assert forbidden.status_code == 403

    saved = client.put(
        "/api/v1/admin/model-default",
        headers=auth_headers(admin_tokens),
        json={"api_key": default_key, "base_url": "https://gateway.example.com/v1"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["source"] == "database"
    assert saved.json()["key_configured"] is True
    assert default_key not in saved.text

    from sqlalchemy import select

    from hub.database import SessionLocal
    from hub.models import ModelDefault

    with SessionLocal() as db:
        row = db.scalar(select(ModelDefault))
        assert row is not None
        assert row.api_key_encrypted
        assert default_key not in row.api_key_encrypted

    member_status = client.get(
        "/api/v1/workspace/model-credential", headers=auth_headers(member_tokens)
    )
    assert member_status.status_code == 200
    assert member_status.json()["source"] == "platform"
    assert member_status.json()["default_base_url"] == "https://gateway.example.com/v1"

    personal_key = "sk-member-personal-key-1234567890"
    personal = client.put(
        "/api/v1/workspace/model-credential",
        headers=auth_headers(member_tokens),
        json={"api_key": personal_key},
    )
    assert personal.status_code == 200
    assert personal.json()["source"] == "personal"

    fallback = client.delete(
        "/api/v1/workspace/model-credential", headers=auth_headers(member_tokens)
    )
    assert fallback.status_code == 200
    assert fallback.json()["source"] == "platform"

    cleared = client.put(
        "/api/v1/admin/model-default",
        headers=auth_headers(admin_tokens),
        json={"base_url": "https://gateway.example.com/v1", "clear_key": True},
    )
    assert cleared.status_code == 200
    assert cleared.json()["source"] == "none"
    assert (
        client.get(
            "/api/v1/workspace/model-credential", headers=auth_headers(member_tokens)
        ).json()["source"]
        == "none"
    )


def test_platform_key_is_fallback_and_invalid_keys_are_rejected(
    client, make_user, login, auth_headers, monkeypatch
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    tokens = login(username="member")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-platform-key-1234567890")
    response = client.get("/api/v1/workspace/model-credential", headers=auth_headers(tokens))
    assert response.status_code == 200
    assert response.json()["source"] == "platform"

    invalid = client.put(
        "/api/v1/workspace/model-credential",
        headers=auth_headers(tokens),
        json={"api_key": "short"},
    )
    assert invalid.status_code == 422
    whitespace = client.put(
        "/api/v1/workspace/model-credential",
        headers=auth_headers(tokens),
        json={"api_key": "sk-key with spaces 1234567890"},
    )
    assert whitespace.status_code == 422
