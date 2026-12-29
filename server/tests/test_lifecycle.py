import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from hub.config import get_settings
from hub.database import SessionLocal
from hub.lifecycle import purge_due
from hub.models import (
    Conversation,
    DataDeletionNotice,
    LifecycleAudit,
    Notification,
    SystemLifecycle,
    User,
)


def _admin_delete(client, headers, mode, confirmation="DELETE ADMIN"):
    return client.post(
        "/api/v1/admin/lifecycle/delete-admin",
        headers=headers,
        json={
            "password": "correct-horse-123",
            "confirmation": confirmation,
            "retention_mode": mode,
        },
    )


def test_admin_retain_mode_freezes_and_allows_user_takeover(
    client, make_user, login, auth_headers, bootstrap_admin_payload
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    admin_tokens = login(username="admin")
    member_tokens = login(username="member")
    settings = get_settings()
    workspace = Path(settings.workspace_root) / "member"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "keep.txt").write_text("keep", encoding="utf-8")

    bad = _admin_delete(client, auth_headers(admin_tokens), "retain", "WRONG")
    assert bad.status_code == 409
    assert client.get("/api/v1/auth/me", headers=auth_headers(admin_tokens)).status_code == 200

    deleted = _admin_delete(client, auth_headers(admin_tokens), "retain")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["state"] == "DORMANT"
    assert client.get("/api/v1/auth/me", headers=auth_headers(admin_tokens)).status_code == 401
    assert client.get("/api/v1/auth/me", headers=auth_headers(member_tokens)).status_code == 200
    frozen = client.get("/api/v1/workspace", headers=auth_headers(member_tokens))
    assert frozen.status_code == 403
    assert client.get("/api/v1/account/export", headers=auth_headers(member_tokens)).status_code == 200
    me = client.get("/api/v1/lifecycle/me", headers=auth_headers(member_tokens)).json()
    assert me["state"] == "DORMANT"
    assert me["account_state"] == "frozen"
    assert me["notice"] is None

    bootstrap = client.get("/api/v1/bootstrap/status").json()
    assert bootstrap["initialized"] is False
    assert bootstrap["user_access_allowed"] is True
    new_admin = client.post(
        "/api/v1/bootstrap/admin",
        json=bootstrap_admin_payload(
            username="new-admin",
            display_name="New Admin",
            password="new-admin-password-123",
        ),
    )
    assert new_admin.status_code == 201, new_admin.text
    new_tokens = new_admin.json()
    users = client.get("/api/v1/admin/lifecycle/users", headers=auth_headers(new_tokens))
    assert users.status_code == 200, users.text
    assert [user["username"] for user in users.json()] == ["member"]
    request = client.post(
        "/api/v1/admin/lifecycle/takeover",
        headers=auth_headers(new_tokens),
        json={"user_ids": [users.json()[0]["id"]]},
    )
    assert request.status_code == 200, request.text
    request_id = request.json()["request_ids"][0]
    accepted = client.post(
        f"/api/v1/lifecycle/takeover/{request_id}/accept",
        headers=auth_headers(member_tokens),
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["account_state"] == "active"
    assert client.get("/api/v1/workspace", headers=auth_headers(member_tokens)).status_code == 200


def test_admin_purge_mode_notifies_and_purges_only_after_72_hours(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    admin_tokens = login(username="admin")
    member_tokens = login(username="member")
    settings = get_settings()
    home = Path(settings.dsh_home_root) / "member"
    workspace = Path(settings.workspace_root) / "member"
    shutil.rmtree(home, ignore_errors=True)
    shutil.rmtree(workspace, ignore_errors=True)
    home.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)
    (home / "session.json").write_text("{}", encoding="utf-8")
    (workspace / "file.txt").write_text("delete me", encoding="utf-8")

    deleted = _admin_delete(client, auth_headers(admin_tokens), "purge")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["state"] == "PURGE_GRACE"
    me = client.get("/api/v1/lifecycle/me", headers=auth_headers(member_tokens))
    assert me.status_code == 200, me.text
    notice = me.json()["notice"]
    assert notice["status"] == "delivered"
    assert notice["purge_eligible_at"] is not None

    with SessionLocal() as db:
        row = db.get(DataDeletionNotice, notice["id"])
        row.purge_eligible_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    with SessionLocal() as db:
        purged = purge_due(db, settings)
    assert purged
    assert not home.exists()
    assert not workspace.exists()
    assert client.post(
        "/api/v1/auth/login", json={"username": "member", "password": "correct-horse-123"}
    ).status_code == 401
    with SessionLocal() as db:
        assert db.scalar(select(User.id).where(User.username == "member")) is None
        assert db.scalar(select(LifecycleAudit).where(LifecycleAudit.action == "user.purged")) is not None


def test_admin_rejection_keeps_data_frozen_indefinitely(
    client, make_user, login, auth_headers, bootstrap_admin_payload
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    admin_tokens = login(username="admin")
    member_tokens = login(username="member")
    deleted = _admin_delete(client, auth_headers(admin_tokens), "retain")
    assert deleted.status_code == 200
    new_admin = client.post(
        "/api/v1/bootstrap/admin",
        json=bootstrap_admin_payload(
            username="new-admin",
            display_name="New Admin",
            password="new-admin-password-123",
        ),
    ).json()
    frozen = client.get("/api/v1/admin/lifecycle/users", headers=auth_headers(new_admin)).json()
    request_id = client.post(
        "/api/v1/admin/lifecycle/takeover",
        headers=auth_headers(new_admin),
        json={"user_ids": [frozen[0]["id"]]},
    ).json()["request_ids"][0]
    rejected = client.post(
        f"/api/v1/lifecycle/takeover/{request_id}/reject",
        headers=auth_headers(member_tokens),
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["account_state"] == "frozen_rejected"
    assert client.get("/api/v1/workspace", headers=auth_headers(member_tokens)).status_code == 403
    assert client.get("/api/v1/account/export", headers=auth_headers(member_tokens)).status_code == 200
    assert client.get("/api/v1/admin/lifecycle/users", headers=auth_headers(new_admin)).json() == []


def test_member_self_delete_freezes_then_purges_after_grace(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    member = make_user(username="member", role="member")
    member_tokens = login(username="member")
    settings = get_settings()
    workspace = Path(settings.workspace_root) / "member"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "keep.txt").write_text("keep", encoding="utf-8")
    with SessionLocal() as db:
        db.add(Conversation(owner_id=member.id, title="team-shared", shared=True))
        db.add(Conversation(owner_id=member.id, title="private", shared=False))
        db.commit()

    bad_phrase = client.post(
        "/api/v1/lifecycle/self-delete",
        headers=auth_headers(member_tokens),
        json={"password": "correct-horse-123", "confirmation": "WRONG"},
    )
    assert bad_phrase.status_code == 409
    bad_password = client.post(
        "/api/v1/lifecycle/self-delete",
        headers=auth_headers(member_tokens),
        json={"password": "wrong-password", "confirmation": "DELETE MY ACCOUNT"},
    )
    assert bad_password.status_code == 409
    ok = client.post(
        "/api/v1/lifecycle/self-delete",
        headers=auth_headers(member_tokens),
        json={"password": "correct-horse-123", "confirmation": "DELETE MY ACCOUNT"},
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["account_state"] == "frozen"
    assert body["purge_eligible_at"] is not None
    assert client.get("/api/v1/auth/me", headers=auth_headers(member_tokens)).status_code == 401
    frozen_tokens = login(username="member")
    assert client.get("/api/v1/account/export", headers=auth_headers(frozen_tokens)).status_code == 200

    with SessionLocal() as db:
        assert purge_due(db, settings) == []
        notice = db.scalar(
            select(DataDeletionNotice).where(DataDeletionNotice.user_id == member.id)
        )
        assert notice is not None and notice.status == "delivered"
        assert notice.purge_eligible_at is not None
        notice.purge_eligible_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
        purged = purge_due(db, settings)
        assert len(purged) == 1
        assert db.get(User, member.id) is None
        remaining = db.scalars(
            select(Conversation).where(Conversation.owner_id == member.id)
        ).all()
        assert remaining == []
        requested = db.scalar(
            select(LifecycleAudit).where(
                LifecycleAudit.action == "user.self_delete_requested"
            )
        )
        assert requested is not None
        assert requested.metadata_json["shared_conversations"] == 1
        purged_audit = db.scalar(
            select(LifecycleAudit).where(LifecycleAudit.action == "user.purged")
        )
        assert purged_audit is not None
        assert purged_audit.metadata_json["shared_conversations_deleted"] == 1
    assert not (workspace / "keep.txt").exists()


def test_purge_failure_is_audited_once_and_counted(
    client, make_user, login, auth_headers, monkeypatch
):
    make_user(username="admin", role="admin")
    member = make_user(username="member", role="member")
    admin_headers = auth_headers(login(username="admin"))
    settings = get_settings()
    with SessionLocal() as db:
        user = db.get(User, member.id)
        user.account_state = "frozen"
        now = datetime.now(timezone.utc)
        db.add(
            DataDeletionNotice(
                user_id=user.id,
                reason="test",
                status="delivered",
                delivered_at=now,
                purge_eligible_at=now - timedelta(seconds=1),
            )
        )
        db.commit()

    def boom(_root, _username):
        raise OSError("disk full")

    monkeypatch.setattr("hub.lifecycle._remove_user_root", boom)
    with SessionLocal() as db:
        assert purge_due(db, settings) == []
        assert purge_due(db, settings) == []
        failures = list(
            db.scalars(
                select(LifecycleAudit).where(LifecycleAudit.action == "user.purge_failed")
            )
        )
        assert len(failures) == 1
    preview = client.get("/api/v1/admin/lifecycle/preview", headers=admin_headers)
    assert preview.status_code == 200, preview.text
    assert preview.json()["purge_failed"] == 1


def test_lifecycle_notifications_use_email_when_smtp_configured(
    client, make_user, login, auth_headers, monkeypatch
):
    make_user(username="admin", role="admin")
    member = make_user(username="member", role="member")
    with SessionLocal() as db:
        row = db.get(User, member.id)
        row.email = "member@example.com"
        db.commit()
    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "aop@example.com")
    sent = []
    monkeypatch.setattr(
        "hub.notifications.send_email",
        lambda to, subject, body, html_body=None, config=None: sent.append(
            (to, subject, body)
        ),
    )
    response = _admin_delete(client, auth_headers(login(username="admin")), "retain")
    assert response.status_code == 200, response.text
    assert sent and sent[0][0] == "member@example.com"
    assert "管理员已注销" in sent[0][1]
    with SessionLocal() as db:
        records = list(
            db.scalars(
                select(Notification).where(Notification.kind == "lifecycle")
            )
        )
        assert len(records) == 1
        assert records[0].email_status == "sent"
        assert records[0].user_id == member.id
