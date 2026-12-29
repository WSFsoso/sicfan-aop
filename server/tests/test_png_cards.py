import base64
import binascii
import json
import struct


def chunk(kind: bytes, payload: bytes) -> bytes:
    crc = binascii.crc32(kind + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)


def make_png(card: dict) -> bytes:
    encoded = base64.b64encode(json.dumps(card).encode("utf-8"))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"tEXt", b"chara\x00" + encoded)
        + chunk(b"IEND", b"")
    )


def test_png_character_card_import(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    png = make_png(
        {
            "spec": "chara_card_v2",
            "spec_version": "2.0",
            "data": {"name": "PNG Role", "description": "from png", "tags": ["png"]},
        }
    )
    imported = client.post(
        "/api/v1/roles/import-png", headers={**headers, "Content-Type": "image/png"}, content=png
    )
    assert imported.status_code == 201, imported.text
    assert imported.json()["name"] == "PNG Role"
    exported = client.get(f"/api/v1/roles/{imported.json()['id']}/export", headers=headers)
    assert exported.status_code == 200
    assert exported.json()["data"]["name"] == "PNG Role"


def test_png_without_card_and_bad_crc_are_rejected(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = {**auth_headers(login(username="member")), "Content-Type": "image/png"}
    no_card = b"\x89PNG\r\n\x1a\n" + chunk(b"IEND", b"")
    assert client.post("/api/v1/roles/import-png", headers=headers, content=no_card).status_code == 422
    corrupted = bytearray(make_png({"name": "Bad CRC"}))
    corrupted[20] ^= 0xFF
    assert client.post("/api/v1/roles/import-png", headers=headers, content=bytes(corrupted)).status_code == 422
    assert client.post(
        "/api/v1/roles/import-png", headers=headers, content=b"not a png"
    ).status_code == 422


def test_png_avatar_upload_and_export_with_embedded_card(
    client, make_user, login, auth_headers
):
    from hub.png_card import embed_card_in_png, extract_card_from_png, placeholder_png

    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    make_user(username="other", role="member")
    headers = auth_headers(login(username="member"))
    other_headers = auth_headers(login(username="other"))
    card = {
        "spec": "chara_card_v2",
        "spec_version": "2.0",
        "data": {"name": "Avatar Role", "description": "avatar", "tags": ["png"]},
    }
    png = embed_card_in_png(placeholder_png(32, 32), card)
    imported = client.post(
        "/api/v1/roles/import-png",
        headers={**headers, "Content-Type": "image/png"},
        content=png,
    )
    assert imported.status_code == 201, imported.text
    role = imported.json()
    assert role["has_avatar"] is True
    avatar = client.get(f"/api/v1/roles/{role['id']}/avatar", headers=headers)
    assert avatar.status_code == 200
    assert avatar.content.startswith(b"\x89PNG")
    assert client.get(
        f"/api/v1/roles/{role['id']}/avatar", headers=other_headers
    ).status_code == 404
    exported = client.get(f"/api/v1/roles/{role['id']}/export-png", headers=headers)
    assert exported.status_code == 200
    extracted = extract_card_from_png(exported.content)
    assert extracted["data"]["name"] == "Avatar Role"
    no_avatar = client.post(
        "/api/v1/roles",
        headers=headers,
        json={"name": "No Avatar"},
    ).json()
    placed = client.get(
        f"/api/v1/roles/{no_avatar['id']}/export-png", headers=headers
    )
    assert placed.status_code == 200
    assert extract_card_from_png(placed.content)["data"]["name"] == "No Avatar"
    assert client.post(
        f"/api/v1/roles/{role['id']}/avatar",
        headers={**headers, "Content-Type": "image/png"},
        content=b"not a png",
    ).status_code == 422
