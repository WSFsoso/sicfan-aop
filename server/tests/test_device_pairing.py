def test_terminal_pairing_code_creates_device_once(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    tokens = login(username="member")
    assert client.post("/api/v1/devices/pairing-code").status_code == 401
    created = client.post("/api/v1/devices/pairing-code", headers=auth_headers(tokens))
    assert created.status_code == 200, created.text
    code = created.json()["code"]
    assert len(code) == 8
    paired = client.post(
        "/api/v1/devices/pair",
        json={
            "code": code,
            "name": "Alice terminal",
            "platform": "windows",
            "capabilities": ["dsh.run"],
        },
    )
    assert paired.status_code == 201, paired.text
    device = paired.json()
    assert device["device_key"].startswith("dsh_device_")
    assert device["shared"] is False
    assert "device_key" not in client.get(
        "/api/v1/devices", headers=auth_headers(tokens)
    ).json()[0]
    reused = client.post(
        "/api/v1/devices/pair",
        json={
            "code": code,
            "name": "Replay terminal",
            "platform": "windows",
            "capabilities": ["dsh.run"],
        },
    )
    assert reused.status_code == 401
    invalid = client.post(
        "/api/v1/devices/pair",
        json={
            "code": "ZZZZZZZZ",
            "name": "Invalid terminal",
            "platform": "windows",
            "capabilities": ["dsh.run"],
        },
    )
    assert invalid.status_code == 401
    unsupported = client.post(
        "/api/v1/devices/pair",
        json={
            "code": "ZZZZZZZZ",
            "name": "Invalid terminal",
            "platform": "windows",
            "capabilities": ["fs.root"],
        },
    )
    assert unsupported.status_code == 422


def test_device_short_lived_token_authenticates_task_polling(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    tokens = login(username="member")
    device = client.post(
        "/api/v1/devices",
        headers=auth_headers(tokens),
        json={"name": "token terminal", "platform": "windows", "capabilities": ["dsh.run"]},
    ).json()
    missing = client.post("/api/v1/devices/token")
    assert missing.status_code == 401
    issued = client.post(
        "/api/v1/devices/token", headers={"X-Device-Key": device["device_key"]}
    )
    assert issued.status_code == 200, issued.text
    payload = issued.json()
    assert payload["token_type"] == "Device"
    assert payload["scopes"] == ["dsh.run"]
    assert payload["expires_in"] == 900
    polling = client.get(
        f"/api/v1/devices/{device['id']}/tasks",
        headers={"Authorization": f"Device {payload['access_token']}"},
    )
    assert polling.status_code == 200, polling.text
    client.post(
        f"/api/v1/devices/{device['id']}/revoke", headers=auth_headers(tokens)
    )
    revoked = client.get(
        f"/api/v1/devices/{device['id']}/tasks",
        headers={"Authorization": f"Device {payload['access_token']}"},
    )
    assert revoked.status_code == 401
    legacy = client.get(
        f"/api/v1/devices/{device['id']}/tasks",
        headers={"X-Device-Key": device["device_key"]},
    )
    assert legacy.status_code == 401


def test_device_key_rotation_invalidates_old_key_and_tokens(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    tokens = login(username="member")
    device = client.post(
        "/api/v1/devices",
        headers=auth_headers(tokens),
        json={"name": "rotating terminal", "platform": "macos", "capabilities": ["dsh.run"]},
    ).json()
    old_token = client.post(
        "/api/v1/devices/token", headers={"X-Device-Key": device["device_key"]}
    ).json()["access_token"]
    rotated = client.post(
        "/api/v1/devices/rotate-key", headers={"X-Device-Key": device["device_key"]}
    )
    assert rotated.status_code == 200, rotated.text
    new_key = rotated.json()["device_key"]
    assert new_key != device["device_key"]
    assert client.get(
        f"/api/v1/devices/{device['id']}/tasks",
        headers={"Authorization": f"Device {old_token}"},
    ).status_code == 401
    assert client.post(
        "/api/v1/devices/token", headers={"X-Device-Key": device["device_key"]}
    ).status_code == 401
    new_token = client.post(
        "/api/v1/devices/token", headers={"X-Device-Key": new_key}
    )
    assert new_token.status_code == 200, new_token.text
