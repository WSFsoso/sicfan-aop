def _activate(client, role_id, headers):
    preview = client.get(f"/api/v1/roles/{role_id}/activation-preview", headers=headers)
    assert preview.status_code == 200, preview.text
    response = client.post(
        f"/api/v1/roles/{role_id}/activate",
        headers=headers,
        json={"confirm": True, "policy_hash": preview.json()["policy_hash"]},
    )
    assert response.status_code == 200, response.text
    return response


def test_role_activation_and_role_scoped_terminal_task(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    tokens = login(username="member")
    headers = auth_headers(tokens)
    first = client.post(
        "/api/v1/roles",
        headers=headers,
        json={"name": "Analyst", "description": "分析角色", "card": {"persona": "analyst"}},
    )
    assert first.status_code == 201, first.text
    second = client.post(
        "/api/v1/roles",
        headers=headers,
        json={"name": "Writer", "description": "写作角色", "card": {}, "policy": {"terminal": True, "files": "write"}},
    )
    assert second.status_code == 201, second.text
    first_id = first.json()["id"]
    second_id = second.json()["id"]
    assert _activate(client, first_id, headers).json()["active"] is True
    unconfirmed = client.post(
        f"/api/v1/roles/{second_id}/activate",
        headers=headers,
        json={"confirm": False, "policy_hash": ""},
    )
    assert unconfirmed.status_code == 409
    assert _activate(client, second_id, headers).json()["active"] is True
    roles = client.get("/api/v1/roles", headers=headers).json()
    assert [role["active"] for role in roles] == [False, True]

    device = client.post(
        "/api/v1/devices",
        headers=headers,
        json={"name": "role terminal", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    issued = client.post(
        f"/api/v1/roles/{second_id}/terminal-token",
        headers=headers,
        json={"device_id": device["id"]},
    )
    assert issued.status_code == 200, issued.text
    role_token = issued.json()["access_token"]
    assert issued.json()["scopes"] == ["dsh.run"]
    device_role = client.post(
        "/api/v1/role/token", headers={"X-Device-Key": device["device_key"]}
    )
    assert device_role.status_code == 200, device_role.text
    assert device_role.json()["role_id"] == second_id
    device_role_headers = {"Authorization": f"Role {device_role.json()['access_token']}"}
    assert client.get("/api/v1/role/devices", headers=device_role_headers).status_code == 200
    runtime = client.get(
        "/api/v1/role/role-runtime", headers={"X-Device-Key": device["device_key"]}
    )
    assert runtime.status_code == 200, runtime.text
    assert runtime.json()["role_id"] == second_id
    assert runtime.json()["policy"]["terminal"] is True
    role_headers = {"Authorization": f"Role {role_token}"}

    task = client.post(
        "/api/v1/role/tasks",
        headers=role_headers,
        json={"kind": "dsh.run", "payload": {"prompt": "summarize"}},
    )
    assert task.status_code == 201, task.text
    assert task.json()["role_id"] == second_id
    assert client.get(
        f"/api/v1/role/tasks/{task.json()['id']}", headers=role_headers
    ).status_code == 200
    devices = client.get("/api/v1/role/devices", headers=role_headers)
    assert devices.status_code == 200
    assert [item["id"] for item in devices.json()] == [device["id"]]
    listed = client.get("/api/v1/role/tasks", headers=role_headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [task.json()["id"]]
    project = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Role Project", "workspace_path": "/tmp/role-project"},
    ).json()
    bound = client.post(
        f"/api/v1/projects/{project['id']}/roles",
        headers=headers,
        json={"role_id": second_id, "access": "write", "is_default": True},
    )
    assert bound.status_code == 200, bound.text
    role_projects = client.get("/api/v1/role/projects", headers=role_headers)
    assert role_projects.status_code == 200
    assert role_projects.json()[0]["id"] == project["id"]
    assert "workspace_path" not in role_projects.json()[0]
    registered = client.post(
        "/api/v1/role/sessions",
        headers=role_headers,
        json={"project_id": project["id"], "session_id": "role-session-test", "title": "test"},
    )
    assert registered.status_code == 201, registered.text
    assert registered.json()["project_id"] == project["id"]

    device_task = client.post(
        "/api/v1/devices/token", headers={"X-Device-Key": device["device_key"]}
    ).json()["access_token"]
    polled = client.get(
        f"/api/v1/devices/{device['id']}/tasks",
        headers={"Authorization": f"Device {device_task}"},
    )
    assert polled.status_code == 200
    assert [item["id"] for item in polled.json()] == [task.json()["id"]]

    assert client.get("/api/v1/roles", headers=role_headers).status_code == 401
    assert client.post(
        "/api/v1/devices",
        headers=role_headers,
        json={"name": "forbidden", "platform": "linux"},
    ).status_code == 401
    assert client.post(
        "/api/v1/roles", headers=role_headers, json={"name": "recursive"}
    ).status_code == 401

    client.post(f"/api/v1/roles/{second_id}/deactivate", headers=headers)
    expired = client.get(
        f"/api/v1/role/tasks/{task.json()['id']}", headers=role_headers
    )
    assert expired.status_code == 403


def test_role_task_rejects_foreign_device_and_inactive_role(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    make_user(username="other", role="member")
    member = login(username="member")
    other = login(username="other")
    role = client.post(
        "/api/v1/roles",
        headers=auth_headers(member),
        json={"name": "Owner role", "policy": {"terminal": True, "files": "write"}},
    ).json()
    _activate(client, role["id"], auth_headers(member))
    other_device = client.post(
        "/api/v1/devices",
        headers=auth_headers(other),
        json={"name": "other", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    assert client.post(
        f"/api/v1/roles/{role['id']}/terminal-token",
        headers=auth_headers(member),
        json={"device_id": other_device["id"]},
    ).status_code == 404


def test_role_policy_blocks_terminal_and_reserves_management(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    forbidden = client.post(
        "/api/v1/roles",
        headers=headers,
        json={"name": "bad", "policy": {"allow_role_creation": True}},
    )
    assert forbidden.status_code == 422
    reserved = client.post(
        "/api/v1/roles",
        headers=headers,
        json={"name": "reserved", "policy": {"allowed_tools": ["roles.create"]}},
    )
    assert reserved.status_code == 422
    role = client.post(
        "/api/v1/roles",
        headers=headers,
        json={"name": "no terminal", "policy": {"terminal": False}},
    ).json()
    preview = client.get(
        f"/api/v1/roles/{role['id']}/activation-preview", headers=headers
    )
    assert preview.status_code == 200
    assert any("终端权限关闭" in item for item in preview.json()["warnings"])
    activated = _activate(client, role["id"], headers)
    assert activated.status_code == 200
    device = client.post(
        "/api/v1/devices",
        headers=headers,
        json={"name": "terminal", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    denied = client.post(
        f"/api/v1/roles/{role['id']}/terminal-token",
        headers=headers,
        json={"device_id": device["id"]},
    )
    assert denied.status_code == 409


def test_role_terminal_hourly_limit(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    role = client.post(
        "/api/v1/roles",
        headers=headers,
        json={
            "name": "limited",
            "policy": {"terminal": True, "files": "write", "max_terminal_tasks_per_hour": 1},
        },
    ).json()
    _activate(client, role["id"], headers)
    device = client.post(
        "/api/v1/devices",
        headers=headers,
        json={"name": "limited terminal", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    token = client.post(
        f"/api/v1/roles/{role['id']}/terminal-token",
        headers=headers,
        json={"device_id": device["id"]},
    ).json()["access_token"]
    role_headers = {"Authorization": f"Role {token}"}
    first = client.post(
        "/api/v1/role/tasks", headers=role_headers, json={"payload": {"prompt": "one"}}
    )
    assert first.status_code == 201, first.text
    second = client.post(
        "/api/v1/role/tasks", headers=role_headers, json={"payload": {"prompt": "two"}}
    )
    assert second.status_code == 429


def test_role_task_idempotency(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    role = client.post(
        "/api/v1/roles",
        headers=headers,
        json={"name": "idem", "policy": {"terminal": True, "files": "write"}},
    ).json()
    _activate(client, role["id"], headers)
    device = client.post(
        "/api/v1/devices",
        headers=headers,
        json={"name": "idem terminal", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    token = client.post(
        f"/api/v1/roles/{role['id']}/terminal-token",
        headers=headers,
        json={"device_id": device["id"]},
    ).json()["access_token"]
    role_headers = {"Authorization": f"Role {token}", "Idempotency-Key": "role-task-1"}
    payload = {"prompt": "once"}
    first = client.post("/api/v1/role/tasks", headers=role_headers, json={"payload": payload})
    second = client.post("/api/v1/role/tasks", headers=role_headers, json={"payload": payload})
    assert first.status_code == 201
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    conflict = client.post(
        "/api/v1/role/tasks", headers=role_headers, json={"payload": {"prompt": "different"}}
    )
    assert conflict.status_code == 409


def test_role_terminal_requires_write_scope(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    for files in ("none", "read"):
        response = client.post(
            "/api/v1/roles",
            headers=headers,
            json={"name": f"unsafe-{files}", "policy": {"terminal": True, "files": files}},
        )
        assert response.status_code == 422
        assert "files=write" in response.text
    ok = client.post(
        "/api/v1/roles",
        headers=headers,
        json={"name": "safe", "policy": {"terminal": True, "files": "write"}},
    )
    assert ok.status_code == 201, ok.text
    preview = client.get(
        f"/api/v1/roles/{ok.json()['id']}/activation-preview", headers=headers
    ).json()
    assert any("files=write" in item for item in preview["warnings"])


def test_legacy_terminal_policy_without_write_scope_is_blocked(
    client, make_user, login, auth_headers
):
    from hub.database import SessionLocal
    from hub.models import Role

    make_user(username="admin", role="admin")
    member = make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    with SessionLocal() as db:
        role = Role(
            owner_id=member.id,
            name="legacy",
            description="",
            card={},
            policy={"schema_version": 1, "files": "none", "terminal": True},
            active=True,
        )
        db.add(role)
        db.commit()
        role_id = role.id
    preview = client.get(f"/api/v1/roles/{role_id}/activation-preview", headers=headers)
    assert preview.status_code == 409
    device = client.post(
        "/api/v1/devices",
        headers=headers,
        json={"name": "terminal", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    denied = client.post(
        f"/api/v1/roles/{role_id}/terminal-token",
        headers=headers,
        json={"device_id": device["id"]},
    )
    assert denied.status_code == 409
    updated = client.patch(
        f"/api/v1/roles/{role_id}",
        headers=headers,
        json={"policy": {"terminal": True, "files": "write"}},
    )
    assert updated.status_code == 200, updated.text
    assert (
        client.get(
            f"/api/v1/roles/{role_id}/activation-preview", headers=headers
        ).status_code
        == 200
    )
