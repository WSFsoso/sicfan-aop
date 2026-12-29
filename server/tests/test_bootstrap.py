import os

import pytest
from sqlalchemy.exc import IntegrityError


def test_bootstrap_locks_business_until_unique_admin_exists(
    client, login, bootstrap_admin_payload
):
    status = client.get("/api/v1/bootstrap/status")
    assert status.status_code == 200
    assert status.json()["initialized"] is False
    assert status.json()["admin_exists"] is False
    assert status.json()["bootstrap_token_required"] is True
    assert status.json()["bootstrap_token_configured"] is True
    assert status.json()["state"] == "UNINITIALIZED"
    assert status.json()["user_access_allowed"] is False
    blocked = client.post(
        "/api/v1/auth/login", json={"username": "nobody", "password": "not-a-password"}
    )
    assert blocked.status_code == 503
    assert blocked.json()["detail"] == "setup_required"

    wrong = client.post(
        "/api/v1/bootstrap/admin",
        json=bootstrap_admin_payload(
            bootstrap_token="wrong-token-with-at-least-32-characters-xx"
        ),
    )
    assert wrong.status_code == 403

    created = client.post(
        "/api/v1/bootstrap/admin", json=bootstrap_admin_payload()
    )
    assert created.status_code == 201, created.text
    assert created.json()["access_token"]
    assert client.get("/api/v1/bootstrap/status").json()["initialized"] is True

    duplicate = client.post(
        "/api/v1/bootstrap/admin",
        json=bootstrap_admin_payload(
            username="another-admin", display_name="Another"
        ),
    )
    assert duplicate.status_code == 409

    admin_tokens = login()
    member_attempt = client.post(
        "/api/v1/users",
        headers={"Authorization": f"Bearer {admin_tokens['access_token']}"},
        json={
            "username": "second-admin",
            "display_name": "Second",
            "password": "second-password-123",
            "role": "admin",
        },
    )
    assert member_attempt.status_code == 422
    invite_attempt = client.post(
        "/api/v1/admin/invites",
        headers={"Authorization": f"Bearer {admin_tokens['access_token']}"},
        json={"email": "admin2@example.com", "role": "admin"},
    )
    assert invite_attempt.status_code == 422

    from hub.database import SessionLocal
    from hub.models import User
    from hub.security import hash_password

    with SessionLocal() as db:
        db.add(
            User(
                username="db-second-admin",
                display_name="DB Second",
                password_hash=hash_password("second-password-123"),
                role="admin",
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
