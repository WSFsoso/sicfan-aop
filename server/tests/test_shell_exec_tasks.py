import pytest
from fastapi import WebSocketDisconnect


def _headers(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def _device(client, headers, capabilities, name="Shell terminal", platform="linux"):
    response = client.post(
        "/api/v1/devices",
        headers=headers,
        json={"name": name, "platform": platform, "capabilities": capabilities},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _project(client, headers, name="Script Project"):
    response = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": name, "description": "terminal tasks"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_pairing_accepts_shell_exec_and_token_scopes_follow_capabilities(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    code = client.post("/api/v1/devices/pairing-code", headers=headers).json()["code"]
    paired = client.post(
        "/api/v1/devices/pair",
        json={
            "code": code,
            "name": "Member laptop",
            "platform": "windows",
            "capabilities": ["shell.exec"],
        },
    )
    assert paired.status_code == 201, paired.text
    device = paired.json()
    assert device["capabilities"] == ["shell.exec"]
    issued = client.post(
        "/api/v1/devices/token", headers={"X-Device-Key": device["device_key"]}
    )
    assert issued.status_code == 200, issued.text
    assert issued.json()["scopes"] == ["shell.exec"]
    device_headers = {"Authorization": f"Device {issued.json()['access_token']}"}
    assert client.get(
        f"/api/v1/devices/{device['id']}/tasks", headers=device_headers
    ).status_code == 200
    with client.websocket_connect(
        f"/api/v1/ws/devices/{device['id']}", headers=device_headers
    ) as socket:
        assert socket.receive_json()["type"] == "sync.required"

    bad_code = client.post("/api/v1/devices/pairing-code", headers=headers).json()["code"]
    unsupported = client.post(
        "/api/v1/devices/pair",
        json={
            "code": bad_code,
            "name": "Bad terminal",
            "platform": "linux",
            "capabilities": ["shell.exec", "fs.root"],
        },
    )
    assert unsupported.status_code == 422
    bad_enroll = client.post(
        "/api/v1/devices",
        headers=headers,
        json={"name": "Bad enroll", "platform": "linux", "capabilities": ["fs.root"]},
    )
    assert bad_enroll.status_code == 422


def test_shell_exec_task_lifecycle_artifacts_and_result_recording(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    tokens = login(username="member")
    headers = auth_headers(tokens)
    device = _device(client, headers, ["dsh.run", "shell.exec"])
    project = _project(client, headers)

    created = client.post(
        "/api/v1/tasks",
        headers={**headers, "Idempotency-Key": "shell-task-1"},
        json={
            "device_id": device["id"],
            "project_id": project["id"],
            "kind": "shell.exec",
            "payload": {
                "command": "python analyze.py",
                "cwd": "work",
                "timeout_seconds": 90,
                "output_files": ["report.md"],
            },
        },
    )
    assert created.status_code == 201, created.text
    task = created.json()
    assert task["status"] == "queued"
    assert task["kind"] == "shell.exec"

    device_headers = {"X-Device-Key": device["device_key"]}
    polled = client.get(f"/api/v1/devices/{device['id']}/tasks", headers=device_headers)
    assert [item["id"] for item in polled.json()] == [task["id"]]
    acked = client.post(
        f"/api/v1/device/tasks/{task['id']}/ack", headers=device_headers
    )
    assert acked.status_code == 200, acked.text
    assert acked.json()["status"] == "running"

    artifact = client.post(
        f"/api/v1/device/tasks/{task['id']}/artifacts?name=report.md",
        headers={**device_headers, "Content-Type": "application/octet-stream"},
        content=b"# Report\nvalue=42\n",
    )
    assert artifact.status_code == 201, artifact.text
    entry = artifact.json()
    assert entry["name"] == "report.md"
    assert entry["path"] == f"artifacts/{task['id']}/report.md"
    assert entry["size"] == len(b"# Report\nvalue=42\n")

    listed = client.get(
        f"/api/v1/projects/{project['id']}/files?path=artifacts/{task['id']}",
        headers=headers,
    )
    assert listed.status_code == 200, listed.text
    assert [item["name"] for item in listed.json()["entries"]] == ["report.md"]
    downloaded = client.get(
        f"/api/v1/projects/{project['id']}/files/download?path={entry['path']}",
        headers=headers,
    )
    assert downloaded.status_code == 200
    assert downloaded.content == b"# Report\nvalue=42\n"

    completed = client.post(
        f"/api/v1/device/tasks/{task['id']}/result",
        headers=device_headers,
        json={
            "status": "succeeded",
            "result": {
                "worker": "shell",
                "exit_code": 0,
                "timed_out": False,
                "stdout": "done\n",
                "stderr": "",
                "artifacts": [entry],
            },
        },
    )
    assert completed.status_code == 200, completed.text
    stored = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json()
    assert stored["status"] == "succeeded"
    assert stored["result"]["exit_code"] == 0
    assert stored["result"]["stdout"] == "done\n"
    assert stored["result"]["artifacts"][0]["path"] == entry["path"]

    late_upload = client.post(
        f"/api/v1/device/tasks/{task['id']}/artifacts?name=late.txt",
        headers=device_headers,
        content=b"late",
    )
    assert late_upload.status_code == 409


def test_shell_exec_payload_validation(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    tokens = login()
    headers = auth_headers(tokens)
    device = _device(client, headers, ["shell.exec"])
    dsh_only = _device(client, headers, ["dsh.run"], name="AI only")

    base = {"device_id": device["id"], "kind": "shell.exec", "payload": {"command": "echo ok"}}
    assert client.post("/api/v1/tasks", headers=headers, json=base).status_code == 201
    missing_capability = client.post(
        "/api/v1/tasks",
        headers=headers,
        json={"device_id": dsh_only["id"], "kind": "shell.exec", "payload": {"command": "echo ok"}},
    )
    assert missing_capability.status_code == 422
    invalid_payloads = [
        {},
        {"command": ""},
        {"command": "   "},
        {"command": "x" * 20_001},
        {"command": "echo ok", "cwd": "/etc"},
        {"command": "echo ok", "cwd": "../outside"},
        {"command": "echo ok", "cwd": "C:\\Windows"},
        {"command": "echo ok", "timeout_seconds": 0},
        {"command": "echo ok", "timeout_seconds": 3601},
        {"command": "echo ok", "timeout_seconds": True},
        {"command": "echo ok", "output_files": "report.md"},
        {"command": "echo ok", "output_files": ["../escape.txt"]},
        {"command": "echo ok", "output_files": ["/abs/report.md"]},
        {"command": "echo ok", "shell": "bash"},
    ]
    for payload in invalid_payloads:
        response = client.post(
            "/api/v1/tasks",
            headers=headers,
            json={"device_id": device["id"], "kind": "shell.exec", "payload": payload},
        )
        assert response.status_code == 422, (payload, response.text)


def test_artifact_upload_requires_matching_device_and_project(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    tokens = login(username="member")
    headers = auth_headers(tokens)
    owner_device = _device(client, headers, ["shell.exec"], name="Owner terminal")
    other_device = _device(client, headers, ["shell.exec"], name="Other terminal")
    project = _project(client, headers)

    no_project = client.post(
        "/api/v1/tasks",
        headers=headers,
        json={
            "device_id": owner_device["id"],
            "kind": "shell.exec",
            "payload": {"command": "echo ok"},
        },
    ).json()
    rejected = client.post(
        f"/api/v1/device/tasks/{no_project['id']}/artifacts?name=a.txt",
        headers={"X-Device-Key": owner_device["device_key"]},
        content=b"data",
    )
    assert rejected.status_code == 422

    with_project = client.post(
        "/api/v1/tasks",
        headers=headers,
        json={
            "device_id": owner_device["id"],
            "project_id": project["id"],
            "kind": "shell.exec",
            "payload": {"command": "echo ok"},
        },
    ).json()
    wrong_device = client.post(
        f"/api/v1/device/tasks/{with_project['id']}/artifacts?name=a.txt",
        headers={"X-Device-Key": other_device["device_key"]},
        content=b"data",
    )
    assert wrong_device.status_code == 404
    traversal = client.post(
        f"/api/v1/device/tasks/{with_project['id']}/artifacts?name=..",
        headers={"X-Device-Key": owner_device["device_key"]},
        content=b"data",
    )
    assert traversal.status_code == 409

    dsh_task = client.post(
        "/api/v1/tasks",
        headers=headers,
        json={
            "device_id": _device(client, headers, ["dsh.run"], name="Dsh").get("id"),
            "kind": "dsh.run",
            "payload": {},
        },
    )
    assert dsh_task.status_code == 201


def test_shell_only_device_cannot_obtain_role_runtime_access(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    tokens = login(username="member")
    headers = auth_headers(tokens)
    role = client.post(
        "/api/v1/roles",
        headers=headers,
        json={"name": "Analyst", "description": "", "card": {}},
    )
    assert role.status_code == 201, role.text
    shell_device = _device(client, headers, ["shell.exec"], name="Shell only")
    device_headers = {"X-Device-Key": shell_device["device_key"]}
    assert client.post("/api/v1/role/token", headers=device_headers).status_code == 403
    assert client.get("/api/v1/role/role-runtime", headers=device_headers).status_code == 403
    direct = client.post(
        f"/api/v1/roles/{role.json()['id']}/terminal-token",
        headers=headers,
        json={"device_id": shell_device["id"]},
    )
    assert direct.status_code == 409
