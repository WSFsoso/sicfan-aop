from datetime import datetime, timedelta, timezone

from hub.database import SessionLocal
from hub.models import Task
from hub.task_timeout import expire_stale_tasks


def test_stale_queued_task_is_failed(client, make_user, login, auth_headers):
    make_user()
    headers = auth_headers(login())
    device = client.post(
        "/api/v1/devices",
        headers=headers,
        json={"name": "Timeout Device", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    task = client.post(
        "/api/v1/tasks",
        headers=headers,
        json={"device_id": device["id"], "kind": "dsh.run", "payload": {"prompt": "slow"}},
    ).json()
    old = datetime.now(timezone.utc) - timedelta(hours=2)
    with SessionLocal() as db:
        row = db.get(Task, task["id"])
        row.created_at = old
        db.commit()
        changed = expire_stale_tasks(
            db,
            timeout_seconds=60,
            now=datetime.now(timezone.utc),
        )
    assert changed == 1
    stored = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert stored["status"] == "failed"
    assert stored["error"] == "Task timed out"
