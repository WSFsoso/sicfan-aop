import json
from datetime import timedelta

from hub.database import SessionLocal
from hub.models import LifecycleAudit, MessageCard, Task, utcnow
from hub.task_timeout import expire_stale_tasks


def make_user_device(client, tokens, auth_headers, name="ws"):
    r = client.post(
        "/api/v1/devices",
        headers=auth_headers(tokens),
        json={"name": name, "platform": "linux", "capabilities": ["dsh.run"]},
    )
    assert r.status_code == 201, r.text
    return r.json()


def create_task(client, tokens, auth_headers, device_id, key="req-1"):
    r = client.post(
        "/api/v1/tasks",
        headers={**auth_headers(tokens), "Idempotency-Key": key},
        json={"device_id": device_id, "kind": "dsh.run", "payload": {"prompt": "SECRET_PROMPT_XYZ"}},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_task_terminal_cards_and_privacy(client, make_user, login, auth_headers):
    make_user("admin", role="admin")
    make_user("member1", role="member")
    make_user("member2", role="member")
    admin_t = login("admin", "correct-horse-123")
    t1 = login("member1", "correct-horse-123")
    t2 = login("member2", "correct-horse-123")

    d1 = make_user_device(client, t1, auth_headers, "m1-dev")
    d2 = make_user_device(client, t2, auth_headers, "m2-dev")
    task_id = create_task(client, t1, auth_headers, d1["id"], key="c1")

    # No card before task completion.
    assert client.get("/api/v1/cards", headers=auth_headers(t1)).json()["unread"] == 0

    dev_headers = {"X-Device-Key": d1["device_key"]}
    client.post(f"/api/v1/device/tasks/{task_id}/ack", headers=dev_headers)
    done = client.post(
        f"/api/v1/device/tasks/{task_id}/result",
        headers=dev_headers,
        json={"status": "succeeded", "result": {"summary": "DONE_SECRET_OUTPUT"}},
    )
    assert done.status_code == 200

    listing = client.get("/api/v1/cards", headers=auth_headers(t1)).json()
    assert listing["unread"] == 1 and len(listing["items"]) == 1
    card = listing["items"][0]
    assert card["kind"] == "task_status" and card["status"] == "unread"
    assert card["severity"] == "success"
    # No prompt or result content leaks into the card body.
    assert "SECRET_PROMPT_XYZ" not in json.dumps(card)
    assert "DONE_SECRET_OUTPUT" not in json.dumps(card)

    # Idempotent replay (same task completion reported again) does not duplicate card.
    replay = client.post(
        f"/api/v1/device/tasks/{task_id}/result",
        headers=dev_headers,
        json={"status": "succeeded", "result": {"summary": "DONE_SECRET_OUTPUT"}},
    )
    assert replay.status_code == 200
    assert client.get("/api/v1/cards/unread-count", headers=auth_headers(t1)).json()["unread"] == 1

    # Cancel task emits canceled card.
    task_c = create_task(client, t1, auth_headers, d1["id"], key="c2")
    r = client.post(f"/api/v1/tasks/{task_c}/cancel", headers=auth_headers(t1))
    assert r.status_code == 200
    assert client.get("/api/v1/cards/unread-count", headers=auth_headers(t1)).json()["unread"] == 2

    # Member2 sees none of member1's cards; admin also isolated and audited on cross-owner read.
    assert client.get("/api/v1/cards", headers=auth_headers(t2)).json()["unread"] == 0
    admin_list = client.get("/api/v1/cards", headers=auth_headers(admin_t)).json()
    assert admin_list["items"] == []
    r = client.post(f"/api/v1/cards/{card['id']}/read", headers=auth_headers(admin_t))
    assert r.status_code == 404
    with SessionLocal() as db:
        denied = db.query(LifecycleAudit).filter(
            LifecycleAudit.action == "admin.content.access_denied"
        ).all()
        assert any(a.metadata_json.get("resource") == "message_card" for a in denied)

    # Device cross-end read and ack for owner only.
    dev_list = client.get("/api/v1/device/cards", headers=dev_headers).json()["items"]
    assert len(dev_list) == 2
    d2_headers = {"X-Device-Key": d2["device_key"]}
    assert client.post(f"/api/v1/device/cards/{card['id']}/ack", headers=d2_headers).status_code == 404

    r = client.post(f"/api/v1/device/cards/{card['id']}/ack", headers=dev_headers)
    assert r.status_code == 200 and r.json()["status"] == "acked"
    assert len(client.get("/api/v1/device/cards", headers=dev_headers).json()["items"]) == 1
    assert client.get("/api/v1/device/cards?include_acked=true", headers=dev_headers).status_code == 200

    # User mark read + read-all work.
    r = client.post(f"/api/v1/cards/{card['id']}/read", headers=auth_headers(t1))
    assert r.status_code == 200
    r = client.post("/api/v1/cards/read-all", headers=auth_headers(t1))
    assert r.status_code == 200 and r.json()["updated"] == 1
    assert client.get("/api/v1/cards/unread-count", headers=auth_headers(t1)).json()["unread"] == 0


def test_task_timeout_and_export_cards(client, make_user, login, auth_headers):
    make_user("admin", role="admin")
    make_user("member1", role="member")
    t1 = login("member1", "correct-horse-123")
    dev = make_user_device(client, t1, auth_headers, "m1")
    task_id = create_task(client, t1, auth_headers, dev["id"], key="timeout-1")

    with SessionLocal() as db:
        task = db.get(Task, task_id)
        task.created_at = utcnow() - timedelta(hours=2)
        db.commit()
        count = expire_stale_tasks(db, 60)
        assert count == 1
        # Running timeout sweep again produces no duplicate card.
        assert expire_stale_tasks(db, 60) == 0

    listing = client.get("/api/v1/cards", headers=auth_headers(t1)).json()
    assert listing["unread"] == 1
    assert listing["items"][0]["severity"] == "error"
    assert listing["items"][0]["payload"]["status"] == "failed"

    # Export card helper is idempotent and owner-scoped.
    from hub.cards import safe_export_card

    with SessionLocal() as db:
        from hub.models import User

        u = db.query(User).filter_by(username="member1").one()
        safe_export_card(db, "export-1", u.id, True)
        safe_export_card(db, "export-1", u.id, True)
        assert db.query(MessageCard).filter_by(owner_id=u.id).count() == 2
