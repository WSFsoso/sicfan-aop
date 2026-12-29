from sqlalchemy import select

from hub.database import SessionLocal
from hub.models import LifecycleAudit, Project, Role, User
from hub.privacy import ADMIN_CONTENT_DENIED
from hub.security import hash_token


def _user(db, username: str) -> User:
    return db.scalar(select(User).where(User.username == username))


def test_admin_cannot_read_other_users_content_and_denials_are_audited(
    client, make_user, login, auth_headers
):
    admin = make_user()
    member = make_user(username="member", role="member")
    make_user(username="teammate", role="member")
    admin_headers = auth_headers(login())
    member_headers = auth_headers(login(username="member"))
    teammate_headers = auth_headers(login(username="teammate"))

    with SessionLocal() as db:
        admin_id = db.get(User, admin.id).id
        member_id = db.get(User, member.id).id

    # Member creates a private and a group-shared conversation with secret text.
    private = client.post(
        "/api/v1/conversations",
        headers=member_headers,
        json={"title": "Private notes", "shared": False},
    ).json()
    private_secret = "MEMBER_PRIVATE_SECRET_7d1f"
    client.post(
        f"/api/v1/conversations/{private['id']}/messages",
        headers=member_headers,
        json={"content": private_secret, "extra": {}},
    )
    shared = client.post(
        "/api/v1/conversations",
        headers=member_headers,
        json={"title": "Team shared notes", "shared": True},
    ).json()
    shared_secret = "MEMBER_SHARED_SECRET_93ab"
    client.post(
        f"/api/v1/conversations/{shared['id']}/messages",
        headers=member_headers,
        json={"content": shared_secret, "extra": {}},
    )

    # Another member can still read the group-shared conversation.
    teammate_messages = client.get(
        f"/api/v1/conversations/{shared['id']}/messages", headers=teammate_headers
    )
    assert teammate_messages.status_code == 200
    assert [m["content"] for m in teammate_messages.json()] == [shared_secret]

    # Admin cannot read either conversation, even the shared one.
    for conversation_id in (private["id"], shared["id"]):
        for path in (
            f"/api/v1/conversations/{conversation_id}",
            f"/api/v1/conversations/{conversation_id}/messages",
        ):
            response = client.get(path, headers=admin_headers)
            assert response.status_code == 404, (path, response.text)
            assert private_secret not in response.text
            assert shared_secret not in response.text
        patch = client.patch(
            f"/api/v1/conversations/{conversation_id}",
            headers=admin_headers,
            json={"title": "hijacked"},
        )
        assert patch.status_code == 404
    listed = client.get("/api/v1/conversations", headers=admin_headers).json()
    assert [c["id"] for c in listed] == []
    assert client.post(
        f"/api/v1/conversations/{shared['id']}/messages",
        headers=admin_headers,
        json={"content": "admin write attempt", "extra": {}},
    ).status_code == 404

    # Member's device, task payload/result, project and role stay invisible to admin.
    device = client.post(
        "/api/v1/devices",
        headers=member_headers,
        json={"name": "Member workstation", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    task_secret = "MEMBER_TASK_SECRET_4c2e"
    task = client.post(
        "/api/v1/tasks",
        headers=member_headers,
        json={
            "device_id": device["id"],
            "kind": "dsh.run",
            "payload": {"prompt": task_secret},
        },
    ).json()
    project = client.post(
        "/api/v1/projects",
        headers=member_headers,
        json={"name": "Member project", "description": "PROJECT_SECRET_19aa"},
    ).json()
    role = client.post(
        "/api/v1/roles",
        headers=member_headers,
        json={"name": "Member role", "description": "ROLE_SECRET_51bc"},
    ).json()

    for path, secret in (
        (f"/api/v1/tasks/{task['id']}", task_secret),
        (f"/api/v1/projects/{project['id']}", "PROJECT_SECRET_19aa"),
        (f"/api/v1/roles/{role['id']}", "ROLE_SECRET_51bc"),
    ):
        response = client.get(path, headers=admin_headers)
        assert response.status_code == 404, (path, response.text)
        assert secret not in response.text

    assert client.post(
        f"/api/v1/tasks/{task['id']}/cancel", headers=admin_headers
    ).status_code == 404
    assert client.get("/api/v1/tasks", headers=admin_headers).json() == []
    assert client.get("/api/v1/projects", headers=admin_headers).json() == []
    assert client.get("/api/v1/roles", headers=admin_headers).json() == []

    # Admin export and event feed must not include the member's content.
    exported = client.get("/api/v1/account/export", headers=admin_headers)
    assert exported.status_code == 200
    assert shared["id"].encode() not in exported.content
    assert shared_secret.encode() not in exported.content
    assert private_secret.encode() not in exported.content
    events = client.get("/api/v1/events", headers=admin_headers).json()
    assert all(
        event["data"].get("conversation_id") != shared["id"] for event in events
    )
    assert task_secret not in str(events)

    # Admin user listing exposes only management metadata, never content/secrets.
    users = client.get("/api/v1/admin/users", headers=admin_headers).json()
    member_row = next(row for row in users if row["username"] == "member")
    assert "dsh_web_url" not in member_row
    assert "password_hash" not in member_row
    assert not any(
        secret in str(member_row)
        for secret in (private_secret, shared_secret, task_secret, "PROJECT_SECRET_19aa", "ROLE_SECRET_51bc")
    )

    # Sanitized audit rows exist for the admin's denied attempts.
    with SessionLocal() as db:
        audits = list(
            db.scalars(
                select(LifecycleAudit).where(LifecycleAudit.action == ADMIN_CONTENT_DENIED)
            )
        )
        resources = {row.metadata_json["resource"] for row in audits}
        assert {"conversation", "task", "project", "role"} <= resources
        for row in audits:
            assert row.actor_hash == hash_token(admin_id)
            assert row.target_hash in {
                hash_token(private["id"]),
                hash_token(shared["id"]),
                hash_token(task["id"]),
                hash_token(project["id"]),
                hash_token(role["id"]),
            }
            assert set(row.metadata_json) == {"resource", "operation"}
            dumped = str(row.metadata_json)
            assert all(
                secret not in dumped
                for secret in (private_secret, shared_secret, task_secret, "PROJECT_SECRET_19aa")
            )
        # Existing member-to-member shared visibility did not produce admin audits.
        assert len(audits) >= 7

    # Admin's own conversation still works and can be shared by the admin.
    own = client.post(
        "/api/v1/conversations",
        headers=admin_headers,
        json={"title": "Admin shared", "shared": True},
    ).json()
    response = client.post(
        f"/api/v1/conversations/{own['id']}/messages",
        headers=member_headers,
        json={"content": "member post in admin-owned shared chat", "extra": {}},
    )
    assert response.status_code == 201
    messages = client.get(
        f"/api/v1/conversations/{own['id']}/messages", headers=admin_headers
    )
    assert messages.status_code == 200
    assert [m["content"] for m in messages.json()] == [
        "member post in admin-owned shared chat"
    ]
