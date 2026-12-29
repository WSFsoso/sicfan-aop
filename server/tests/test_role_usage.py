def test_role_usage_counts_tasks_and_audit(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    make_user(username="other", role="member")
    tokens = login(username="member")
    headers = auth_headers(tokens)
    other_headers = auth_headers(login(username="other"))

    role = client.post(
        "/api/v1/roles",
        headers=headers,
        json={"name": "Usage role", "policy": {"terminal": True, "files": "write"}},
    )
    assert role.status_code == 201, role.text
    role_id = role.json()["id"]

    empty = client.get(f"/api/v1/roles/{role_id}/usage", headers=headers)
    assert empty.status_code == 200, empty.text
    assert empty.json()["tasks"]["total"] == 0
    assert empty.json()["hourly_limit"] == 20

    preview = client.get(f"/api/v1/roles/{role_id}/activation-preview", headers=headers).json()
    activated = client.post(
        f"/api/v1/roles/{role_id}/activate",
        headers=headers,
        json={"confirm": True, "policy_hash": preview["policy_hash"]},
    )
    assert activated.status_code == 200
    device = client.post(
        "/api/v1/devices",
        headers=headers,
        json={"name": "usage terminal", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    issued = client.post(
        f"/api/v1/roles/{role_id}/terminal-token",
        headers=headers,
        json={"device_id": device["id"]},
    )
    assert issued.status_code == 200, issued.text
    role_headers = {"Authorization": f"Role {issued.json()['access_token']}"}
    task = client.post(
        "/api/v1/role/tasks",
        headers=role_headers,
        json={"kind": "dsh.run", "payload": {"prompt": "usage probe"}},
    )
    assert task.status_code == 201, task.text
    task_id = task.json()["id"]

    usage = client.get(f"/api/v1/roles/{role_id}/usage", headers=headers)
    assert usage.status_code == 200, usage.text
    body = usage.json()
    assert body["active"] is True
    assert body["policy_valid"] is True
    assert body["tasks"]["total"] == 1
    assert body["tasks"]["last_hour"] == 1
    assert body["tasks"]["last_24h"] == 1
    assert body["tasks"]["by_status"] == {"queued": 1}
    assert [item["id"] for item in body["recent_tasks"]] == [task_id]
    actions = [event["action"] for event in body["audit"]]
    assert "role.activated" in actions
    assert "role.terminal_token.issued" in actions
    assert "role.task.dispatched" in actions

    forbidden = client.get(f"/api/v1/roles/{role_id}/usage", headers=other_headers)
    assert forbidden.status_code == 404
