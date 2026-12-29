from hub.admin_recovery import AdminRecoveryError, recover_admin_password
from hub.database import SessionLocal


def test_admin_recovery_rotates_password_and_revokes_sessions(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    old_tokens = login(username="admin")
    assert client.get("/api/v1/auth/me", headers=auth_headers(old_tokens)).status_code == 200

    with SessionLocal() as db:
        recover_admin_password(db, "admin", "new-admin-password-123")

    assert client.get("/api/v1/auth/me", headers=auth_headers(old_tokens)).status_code == 401
    assert (
        client.post(
            "/api/v1/auth/refresh", json={"refresh_token": old_tokens["refresh_token"]}
        ).status_code
        == 401
    )
    assert login(username="admin", password="new-admin-password-123")["access_token"]
    with SessionLocal() as db:
        try:
            recover_admin_password(db, "missing", "new-admin-password-123")
        except AdminRecoveryError:
            pass
        else:
            raise AssertionError("Missing admin should fail")
