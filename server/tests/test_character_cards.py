def test_character_card_v2_import_export_and_isolation(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    make_user(username="other", role="member")
    headers = auth_headers(login(username="member"))
    other_headers = auth_headers(login(username="other"))
    card = {
        "spec": "chara_card_v2",
        "spec_version": "2.0",
        "data": {
            "name": "数学建模分析师",
            "description": "分析数据并给出建模建议",
            "personality": "严谨、简洁",
            "first_mes": "把题目和数据发给我。",
            "alternate_greetings": ["我可以先看数据。"],
            "tags": ["math", "analysis"],
            "creator": "member",
            "character_version": "1.0",
            "extensions": {"aop": {"terminal": True}},
        },
    }
    imported = client.post("/api/v1/roles/import", headers=headers, json=card)
    assert imported.status_code == 201, imported.text
    role = imported.json()
    assert role["name"] == "数学建模分析师"
    assert role["description"] == "分析数据并给出建模建议"
    exported = client.get(f"/api/v1/roles/{role['id']}/export", headers=headers)
    assert exported.status_code == 200
    body = exported.json()
    assert body["spec"] == "chara_card_v2"
    assert body["data"]["name"] == "数学建模分析师"
    assert body["data"]["extensions"]["aop"]["role_id"] == role["id"]
    assert client.get(
        f"/api/v1/roles/{role['id']}/export", headers=other_headers
    ).status_code == 404
    duplicate = client.post("/api/v1/roles/import", headers=headers, json=card)
    assert duplicate.status_code == 409


def test_character_card_v1_compatibility_and_invalid_cards(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    v1 = {
        "name": "Legacy role",
        "description": "legacy description",
        "personality": "calm",
        "first_mes": "hello",
    }
    imported = client.post("/api/v1/roles/import", headers=headers, json=v1)
    assert imported.status_code == 201, imported.text
    assert imported.json()["card"]["spec"] == "chara_card_v2"
    missing = client.post("/api/v1/roles/import", headers=headers, json={"description": "x"})
    assert missing.status_code == 422
    unsupported = client.post(
        "/api/v1/roles/import",
        headers=headers,
        json={"spec": "chara_card_v3", "spec_version": "3.0", "data": {"name": "x"}},
    )
    assert unsupported.status_code == 422
    too_large = client.post(
        "/api/v1/roles/import",
        headers=headers,
        json={"name": "x", "description": "a" * 30_000},
    )
    assert too_large.status_code == 422
