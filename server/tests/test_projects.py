def test_projects_roles_many_to_many(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    make_user(username="other", role="member")
    headers = auth_headers(login(username="member"))
    other_headers = auth_headers(login(username="other"))

    project_a = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Project A", "workspace_path": "/tmp/a"},
    ).json()
    project_b = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Project B", "workspace_path": "/tmp/b"},
    ).json()
    role_a = client.post("/api/v1/roles", headers=headers, json={"name": "Role A"}).json()
    role_b = client.post("/api/v1/roles", headers=headers, json={"name": "Role B"}).json()

    first = client.post(
        f"/api/v1/projects/{project_a['id']}/roles",
        headers=headers,
        json={"role_id": role_a["id"], "access": "write", "is_default": True},
    )
    assert first.status_code == 200, first.text
    assert first.json()["role_name"] == "Role A"
    second = client.post(
        f"/api/v1/projects/{project_a['id']}/roles",
        headers=headers,
        json={"role_id": role_b["id"], "access": "read"},
    )
    assert second.status_code == 200
    shared = client.post(
        f"/api/v1/projects/{project_b['id']}/roles",
        headers=headers,
        json={"role_id": role_a["id"], "access": "read"},
    )
    assert shared.status_code == 200

    roles = client.get(f"/api/v1/projects/{project_a['id']}/roles", headers=headers)
    assert roles.status_code == 200
    assert {item["role_id"] for item in roles.json()} == {role_a["id"], role_b["id"]}
    role_projects = client.get("/api/v1/projects", headers=headers)
    assert role_projects.status_code == 200

    session = client.post(
        f"/api/v1/projects/{project_a['id']}/sessions",
        headers=headers,
        json={
            "role_id": role_a["id"],
            "session_id": "aop-role-a-project-a",
            "title": "Role A on Project A",
        },
    )
    assert session.status_code == 201, session.text
    assert session.json()["project_id"] == project_a["id"]
    listed = client.get(f"/api/v1/projects/{project_a['id']}/sessions", headers=headers)
    assert listed.status_code == 200
    assert [item["session_id"] for item in listed.json()] == ["aop-role-a-project-a"]

    device = client.post(
        "/api/v1/devices",
        headers=headers,
        json={"name": "Project Device", "platform": "linux", "capabilities": ["dsh.run"]},
    ).json()
    task = client.post(
        "/api/v1/tasks",
        headers=headers,
        json={
            "device_id": device["id"],
            "project_id": project_a["id"],
            "kind": "dsh.run",
            "payload": {"prompt": "project task"},
        },
    )
    assert task.status_code == 201, task.text
    project_tasks = client.get(f"/api/v1/projects/{project_a['id']}/tasks", headers=headers)
    assert project_tasks.status_code == 200
    assert [item["id"] for item in project_tasks.json()] == [task.json()["id"]]
    assert client.get(
        f"/api/v1/projects/{project_a['id']}", headers=other_headers
    ).status_code == 404
    unbound = client.post(
        f"/api/v1/projects/{project_b['id']}/sessions",
        headers=headers,
        json={"role_id": role_b["id"], "session_id": "unbound"},
    )
    assert unbound.status_code == 403
    duplicate = client.post(
        f"/api/v1/projects/{project_a['id']}/sessions",
        headers=headers,
        json={"role_id": role_a["id"], "session_id": "aop-role-a-project-a"},
    )
    assert duplicate.status_code == 409
