import base64
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from hub.config import get_settings
from hub.database import SessionLocal
from hub.models import LifecycleAudit, PluginInstallation, User, WorkspaceInstance
from hub.plugins_admin import (
    canonical_signing_payload,
    compute_tree_sha256,
    key_fingerprint,
)

BUNDLE_BODY = b"export const apply = (ctx) => {};\n"


def make_bundle(name="acme-tool", version="0.1.0", permissions=None, patch=True, priv=None):
    permissions = list(permissions or [])
    pkg = {
        "name": name,
        "version": version,
        "type": "module",
        "license": "MIT",
    }
    if patch:
        pkg["dsh"] = {"bundle": {"patch": "./cordis.patch.yml"}}
    files = {
        "package.json": json.dumps(pkg).encode("utf-8"),
        "lib/index.js": BUNDLE_BODY,
    }
    if patch:
        files["cordis.patch.yml"] = b"- insert: []\n"
    tree, entries = compute_tree_sha256(files)
    priv = priv or Ed25519PrivateKey.generate()
    pub_raw = priv.public_key().public_bytes_raw()
    pub_b64 = base64.b64encode(pub_raw).decode("ascii")
    sig = priv.sign(canonical_signing_payload(name, version, tree, permissions))
    body = {
        "name": name,
        "version": version,
        "tree_sha256": tree,
        "permissions": permissions,
        "files": {k: base64.b64encode(v).decode("ascii") for k, v in files.items()},
        "signature": base64.b64encode(sig).decode("ascii"),
        "key_id": key_fingerprint(pub_raw),
        "public_key": pub_b64,
    }
    return body, priv, entries


class FakeSupervisor:
    def __init__(self, fail_users=()):
        self.calls = []
        self.fail_users = set(fail_users)

    def restart_instance(self, user_id, manual=True):
        self.calls.append((user_id, manual))
        if user_id in self.fail_users:
            raise RuntimeError("restart boom")
        return {"user_id": user_id}


@pytest.fixture
def plugin_env(tmp_path, monkeypatch, make_user):
    settings = get_settings().model_copy(
        update={
            "plugin_store_dir": str(tmp_path / "plugin-store"),
            "dsh_home_root": str(tmp_path / "dsh-homes"),
        }
    )
    monkeypatch.setattr("hub.plugins_admin.get_settings", lambda: settings)
    import hub.plugins_admin as pa

    orig_sync = pa.sync_profiles
    monkeypatch.setattr(
        pa,
        "sync_profiles",
        lambda db, s=None: orig_sync(db, settings),
    )
    fake = FakeSupervisor()
    monkeypatch.setattr(pa, "get_supervisor", lambda: fake)

    admin = make_user("admin", role="admin")
    (tmp_path / "dsh-homes" / admin.username / "profiles" / "web").mkdir(parents=True)
    profile_file = (
        tmp_path / "dsh-homes" / admin.username / "profiles" / "web" / "package.json"
    )
    profile_file.write_text(
        json.dumps(
            {
                "name": "dsh-profile-web",
                "dependencies": {},
                "dsh": {"profile": {"bundles": ["@deepseek-ai/dsh-base"]}},
            }
        ),
        encoding="utf-8",
    )
    with SessionLocal() as db:
        db.add(
            WorkspaceInstance(
                user_id=admin.id,
                slug="admin-ws",
                status="running",
                desired_state="running",
            )
        )
        db.commit()
    return {"fake": fake, "profile_file": profile_file, "tmp_path": tmp_path}


def admin_headers(client, login, auth_headers):
    make_resp = client  # login helper uses admin by default
    tokens = login("admin", "correct-horse-123")
    return auth_headers(tokens)


def setup_trusted(client, headers, bundle):
    r = client.post(
        "/api/v1/admin/plugins/trust-keys",
        headers=headers,
        json={"name": "test-publisher", "public_key": bundle["public_key"]},
    )
    assert r.status_code == 201, r.text
    r = client.post(
        "/api/v1/admin/plugins/allowlist",
        headers=headers,
        json={
            "name": bundle["name"],
            "version": bundle["version"],
            "tree_sha256": bundle["tree_sha256"],
            "allowed_permissions": bundle["permissions"],
            "note": "unit test",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_non_admin_cannot_manage_plugins(client, make_user, login, auth_headers, plugin_env):
    make_user("member1", role="member")
    member_tokens = login("member1", "correct-horse-123")
    member_headers = auth_headers(member_tokens)
    bundle, _, _ = make_bundle()
    for method, url, payload in [
        ("GET", "/api/v1/admin/plugins", None),
        ("POST", "/api/v1/admin/plugins/install", bundle),
        ("POST", "/api/v1/admin/plugins/preview-url", {"url": "https://example.com/bundle.json"}),
        ("POST", "/api/v1/admin/plugins/check-updates", {}),
        ("POST", "/api/v1/admin/plugins/acme-tool/settings", {"auto_update": True}),
        ("POST", "/api/v1/admin/plugins/acme-tool/apply-update", {}),
        ("POST", "/api/v1/admin/plugins/trust-keys", {"name": "x", "public_key": bundle["public_key"]}),
        (
            "POST",
            "/api/v1/admin/plugins/allowlist",
            {
                "name": bundle["name"],
                "version": bundle["version"],
                "tree_sha256": bundle["tree_sha256"],
                "allowed_permissions": [],
            },
        ),
    ]:
        resp = client.request(method, url, headers=member_headers, json=payload)
        assert resp.status_code == 403, (method, url, resp.text)


def test_signature_allowlist_and_permission_enforced(client, login, auth_headers, plugin_env):
    headers = admin_headers(client, login, auth_headers)
    bundle, orig_priv, _ = make_bundle(permissions=["network"])

    # Cannot install without trust key.
    r = client.post("/api/v1/admin/plugins/install", headers=headers, json=bundle)
    assert r.status_code == 400

    # Trust key registered, but still not on allowlist -> 403.
    r = client.post(
        "/api/v1/admin/plugins/trust-keys",
        headers=headers,
        json={"name": "pub", "public_key": bundle["public_key"]},
    )
    assert r.status_code == 201
    r = client.post("/api/v1/admin/plugins/install", headers=headers, json=bundle)
    assert r.status_code == 403

    # Add to allowlist with narrower permissions -> extra permission rejected.
    r = client.post(
        "/api/v1/admin/plugins/allowlist",
        headers=headers,
        json={
            "name": bundle["name"],
            "version": bundle["version"],
            "tree_sha256": bundle["tree_sha256"],
            "allowed_permissions": ["network", "fs.read"],
        },
    )
    assert r.status_code == 201

    # Signature from an untrusted key -> 400 even if allowlisted.
    rogue_priv = Ed25519PrivateKey.generate()
    bad_sig = rogue_priv.sign(
        canonical_signing_payload(bundle["name"], bundle["version"], bundle["tree_sha256"], bundle["permissions"])
    )
    tampered = dict(bundle, signature=base64.b64encode(bad_sig).decode("ascii"))
    r = client.post("/api/v1/admin/plugins/install", headers=headers, json=tampered)
    assert r.status_code == 400

    # Tampered file bytes -> tree mismatch -> 400.
    tampered_files = dict(bundle)
    files_copy = dict(bundle["files"])
    files_copy["lib/index.js"] = base64.b64encode(b"malicious()").decode("ascii")
    tampered_files["files"] = files_copy
    r = client.post("/api/v1/admin/plugins/install", headers=headers, json=tampered_files)
    assert r.status_code == 400

    # Unsafe path -> 400.
    bad_path = dict(bundle)
    bad_path["files"] = {**bundle["files"], "../escape.js": base64.b64encode(b"x").decode("ascii")}
    r = client.post("/api/v1/admin/plugins/install", headers=headers, json=bad_path)
    assert r.status_code == 400

    # Valid install -> 200, profile manifest updated, rolling restart executed.
    r = client.post("/api/v1/admin/plugins/install", headers=headers, json=bundle)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "installed"
    assert data["sync"]["manifests_updated"] == 1
    assert len(data["restarts"]) == 1 and data["restarts"][0]["ok"]
    assert plugin_env["fake"].calls

    profile = json.loads(plugin_env["profile_file"].read_text(encoding="utf-8"))
    assert "acme-tool" in profile["dsh"]["profile"]["bundles"]
    assert profile["dsh"]["profile"]["bundles"][0] == "@deepseek-ai/dsh-base"
    assert profile["dependencies"]["acme-tool"].startswith("file:")

    # Audit rows exist and do not leak file source or signature.
    with SessionLocal() as db:
        audits = db.query(LifecycleAudit).filter(LifecycleAudit.action == "plugin.install").all()
        assert len(audits) == 1
        meta_text = json.dumps(audits[0].metadata_json)
        assert "export const apply" not in meta_text
        assert bundle["signature"] not in meta_text

    # Permission ceiling: add permission not in allowlist requires re-signing and is rejected.
    wider, _, _ = make_bundle(name="acme-tool", version="0.1.0", permissions=["network", "shell"])
    wider["key_id"] = bundle["key_id"]
    wider["signature"] = base64.b64encode(
        orig_priv.sign(
            canonical_signing_payload(wider["name"], wider["version"], wider["tree_sha256"], wider["permissions"])
        )
    ).decode("ascii")
    r = client.post("/api/v1/admin/plugins/install", headers=headers, json=wider)
    assert r.status_code == 403


def test_upgrade_rollback_revoke_and_allowlist_removal(client, login, auth_headers, plugin_env):
    headers = admin_headers(client, login, auth_headers)
    b1, priv1, _ = make_bundle(version="0.1.0", permissions=[])
    setup_trusted(client, headers, b1)
    assert client.post("/api/v1/admin/plugins/install", headers=headers, json=b1).status_code == 200

    b2, _, _ = make_bundle(version="0.2.0", permissions=[], priv=priv1)
    r = client.post(
        "/api/v1/admin/plugins/allowlist",
        headers=headers,
        json={
            "name": b2["name"],
            "version": b2["version"],
            "tree_sha256": b2["tree_sha256"],
            "allowed_permissions": [],
        },
    )
    assert r.status_code == 201
    b2_allow_id = r.json()["id"]
    r = client.post("/api/v1/admin/plugins/install", headers=headers, json=b2)
    assert r.status_code == 200
    assert r.json()["previous_version"] == "0.1.0"

    # Rollback to 0.1.0.
    r = client.post("/api/v1/admin/plugins/acme-tool/rollback", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == "0.1.0"

    # Re-upgrade to 0.2.0 then corrupt 0.1.0 on disk -> rollback integrity check blocks.
    assert client.post("/api/v1/admin/plugins/install", headers=headers, json=b2).status_code == 200
    from hub.plugins_admin import safe_store_slug, store_root

    target_old = store_root() / "packages" / safe_store_slug("acme-tool") / "0.1.0" / "lib" / "index.js"
    target_old.write_bytes(b"tampered on disk")
    r = client.post("/api/v1/admin/plugins/acme-tool/rollback", headers=headers)
    assert r.status_code == 409
    # Restore original bytes so subsequent checks exercise allowlist logic.
    target_old.write_bytes(BUNDLE_BODY)

    # Revoke removes from profile dependencies and bundles and restarts instances.
    plugin_env["fake"].calls.clear()
    r = client.post("/api/v1/admin/plugins/acme-tool/revoke", headers=headers)
    assert r.status_code == 200
    assert r.json()["status"] == "revoked"
    assert plugin_env["fake"].calls, "revoke must restart running instances"
    profile = json.loads(plugin_env["profile_file"].read_text(encoding="utf-8"))
    assert "acme-tool" not in profile["dependencies"]
    assert "acme-tool" not in profile["dsh"]["profile"]["bundles"]

    # Rollback target removed from allowlist blocks rollback.
    with SessionLocal() as db:
        inst = db.query(PluginInstallation).filter_by(name="acme-tool").one()
        inst.status = "installed"
        inst.version = "0.2.0"
        inst.previous_version = "0.1.0"
        inst.tree_sha256 = b1["tree_sha256"]
        db.commit()
    assert client.delete(f"/api/v1/admin/plugins/allowlist/{b2_allow_id}", headers=headers).status_code == 200
    # Re-fetch allowlist to find 0.1.0 entry and remove it.
    ov = client.get("/api/v1/admin/plugins", headers=headers).json()
    for entry in ov["allowlist"]:
        if entry["version"] == "0.1.0":
            client.delete(f"/api/v1/admin/plugins/allowlist/{entry['id']}", headers=headers)
    r = client.post("/api/v1/admin/plugins/acme-tool/rollback", headers=headers)
    assert r.status_code == 403

    # Revoked trust key prevents new installs with its signature.
    key_id = b1["key_id"]
    assert client.delete(f"/api/v1/admin/plugins/trust-keys/{key_id}", headers=headers).status_code == 200
    r = client.post("/api/v1/admin/plugins/install", headers=headers, json=b1)
    assert r.status_code == 400


def test_plugin_sign_cli_end_to_end(tmp_path):
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[2]
    script = root / "scripts" / "plugin_sign.py"
    keys_dir = tmp_path / "keys"
    r = subprocess.run(
        [sys.executable, str(script), "keygen", "--out-dir", str(keys_dir), "--name", "pub"],
        capture_output=True, text=True, check=True,
    )
    key_info = json.loads(r.stdout)
    assert "private_key" not in key_info and "private" not in r.stdout.lower() or "private_key_file" in r.stdout
    assert "private_key_file" in key_info

    plugin_dir = tmp_path / "sample-plugin"
    plugin_dir.mkdir()
    (plugin_dir / "package.json").write_text(
        json.dumps({"name": "cli-demo", "version": "1.0.0"}), encoding="utf-8"
    )
    (plugin_dir / "index.js").write_text("export default {};\n", encoding="utf-8")
    out = tmp_path / "bundle.json"
    subprocess.run(
        [
            sys.executable, str(script), "pack", "--dir", str(plugin_dir),
            "--key", key_info["private_key_file"], "--permissions", "network", "--out", str(out),
        ],
        capture_output=True, text=True, check=True,
    )
    bundle = json.loads(out.read_text(encoding="utf-8"))
    priv_raw = base64.b64decode(Path(key_info["private_key_file"]).read_text().strip())
    priv = Ed25519PrivateKey.from_private_bytes(priv_raw)
    priv.public_key().verify(
        base64.b64decode(bundle["signature"]),
        canonical_signing_payload(bundle["name"], bundle["version"], bundle["tree_sha256"], bundle["permissions"]),
    )


@pytest.fixture
def bundle_http_server():
    routes: dict[str, dict] = {}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):  # noqa: N802
            entry = routes.get(self.path)
            if entry is None:
                body = b"not found"
                self.send_response(404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            status_code = entry.get("status", 200)
            body = entry.get("body", b"{}")
            headers = dict(entry.get("headers") or {"Content-Type": "application/json"})
            self.send_response(status_code)
            for key, value in headers.items():
                if value is not None:
                    self.send_header(key, str(value))
            chunked = bool(entry.get("chunked"))
            if chunked:
                self.send_header("Connection", "close")
            elif "Content-Length" not in headers:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            if chunked:
                self.close_connection = True

        def log_message(self, format, *args):  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"routes": routes, "base": f"http://127.0.0.1:{server.server_address[1]}"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.fixture
def allow_loopback_download(monkeypatch):
    """Only for local HTTP test servers; production keeps the real public-IP check."""
    import hub.plugins_admin as pa

    monkeypatch.setattr(pa, "_is_public_ip", lambda raw: True)


def _serve_routes(server, path, body, status=200, headers=None, chunked=False):
    if isinstance(body, (dict, list)):
        body = json.dumps(body).encode("utf-8")
    server["routes"][path] = {
        "status": status,
        "body": body,
        "headers": headers if headers is not None else {"Content-Type": "application/json"},
        "chunked": chunked,
    }
    return server["base"] + path


def _preview(client, headers, url):
    return client.post("/api/v1/admin/plugins/preview-url", headers=headers, json={"url": url})


def test_preview_url_rejects_ssrf_and_invalid_urls(client, login, auth_headers, plugin_env):
    headers = admin_headers(client, login, auth_headers)
    import hub.plugins_admin as pa

    for addr in [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.5",
        "192.168.1.10",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "::1",
        "fe80::1",
        "fc00::1",
    ]:
        assert not pa._is_public_ip(addr), addr
    for addr in ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"]:
        assert pa._is_public_ip(addr), addr

    bad_urls = [
        "http://127.0.0.1:9/bundle.json",
        "http://localhost/bundle.json",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/bundle.json",
        "http://10.0.0.5/bundle.json",
        "http:///bundle.json",
        "file:///etc/passwd",
        "ftp://example.com/bundle.json",
        "http://user:pass@example.com/bundle.json",
        "javascript:alert(1)",
        "http://[::1/bundle.json",
    ]
    for url in bad_urls:
        resp = _preview(client, headers, url)
        assert resp.status_code in (400, 422), (url, resp.status_code, resp.text)


def test_preview_url_one_click_flow(
    client, login, auth_headers, plugin_env, bundle_http_server, allow_loopback_download
):
    headers = admin_headers(client, login, auth_headers)
    bundle, _, _ = make_bundle(permissions=["network"])
    url = _serve_routes(bundle_http_server, "/acme.json", bundle)

    resp = _preview(client, headers, url)
    assert resp.status_code == 200, resp.text
    p = resp.json()
    assert p["name"] == "acme-tool" and p["version"] == "0.1.0"
    assert p["permissions"] == ["network"]
    assert p["file_count"] == 3 and p["total_bytes"] > 0
    assert p["tree_sha256"] == bundle["tree_sha256"]
    assert p["signature_valid"] is True
    assert p["trust"]["status"] == "unknown"
    assert p["needs"] == {"trust_key": True, "allowlist": True}
    assert p["can_install"] is True and p["blocking_reasons"] == []
    assert p["allowlist"]["matched"] is False and p["allowlist"]["needs_entry"] is True
    assert p["public_key"] == bundle["public_key"]
    assert p["key_id"] == bundle["key_id"]
    assert p["source_url"] == url
    assert p["installed"] is None and p["is_upgrade"] is False
    assert "public_key" not in p["bundle"]
    assert p["bundle"]["files"] == bundle["files"]
    assert p["bundle"]["key_id"] == bundle["key_id"]

    # Preview is read-only: nothing installed or audited yet.
    overview = client.get("/api/v1/admin/plugins", headers=headers).json()
    assert overview["installations"] == []
    assert overview["trust_keys"] == [] and overview["allowlist"] == []
    with SessionLocal() as db:
        assert db.query(LifecycleAudit).filter(LifecycleAudit.action.like("plugin.%")).count() == 0

    # Step 1 of the one-click confirmation: trust the embedded public key.
    r = client.post(
        "/api/v1/admin/plugins/trust-keys",
        headers=headers,
        json={"name": "link-publisher", "public_key": p["public_key"]},
    )
    assert r.status_code == 201, r.text
    p2 = _preview(client, headers, url).json()
    assert p2["trust"]["status"] == "trusted" and p2["trust"]["name"] == "link-publisher"
    assert p2["needs"] == {"trust_key": False, "allowlist": True}
    assert p2["can_install"] is True

    # Step 2: allowlist the exact (name, version, tree) with requested permissions.
    r = client.post(
        "/api/v1/admin/plugins/allowlist",
        headers=headers,
        json={
            "name": p2["name"],
            "version": p2["version"],
            "tree_sha256": p2["tree_sha256"],
            "allowed_permissions": p2["permissions"],
            "note": "link install",
        },
    )
    assert r.status_code == 201, r.text
    p3 = _preview(client, headers, url).json()
    assert p3["needs"] == {"trust_key": False, "allowlist": False}
    assert p3["allowlist"]["matched"] is True
    assert p3["allowlist"]["extra_permissions"] == []
    assert p3["can_install"] is True

    # Step 3: submit the exact bundle returned by the preview.
    r = client.post("/api/v1/admin/plugins/install", headers=headers, json=p3["bundle"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "installed"

    p4 = _preview(client, headers, url).json()
    assert p4["installed"]["version"] == "0.1.0"
    assert p4["installed"]["status"] == "installed"
    assert p4["is_upgrade"] is False
    assert p4["can_install"] is True


def test_preview_url_redirects_are_followed_and_bounded(
    client, login, auth_headers, plugin_env, bundle_http_server, allow_loopback_download
):
    headers = admin_headers(client, login, auth_headers)
    bundle, _, _ = make_bundle()
    target = _serve_routes(bundle_http_server, "/acme.json", bundle)
    _serve_routes(bundle_http_server, "/r1", b"", status=302, headers={"Location": "/r2"})
    _serve_routes(bundle_http_server, "/r2", b"", status=301, headers={"Location": target})
    resp = _preview(client, headers, bundle_http_server["base"] + "/r1")
    assert resp.status_code == 200, resp.text
    assert resp.json()["source_url"] == target

    _serve_routes(bundle_http_server, "/loop", b"", status=302, headers={"Location": "/loop"})
    assert _preview(client, headers, bundle_http_server["base"] + "/loop").status_code == 400

    _serve_routes(
        bundle_http_server, "/to-local", b"", status=302, headers={"Location": "http://localhost/acme.json"}
    )
    assert _preview(client, headers, bundle_http_server["base"] + "/to-local").status_code == 400

    _serve_routes(
        bundle_http_server, "/to-file", b"", status=302, headers={"Location": "file:///etc/passwd"}
    )
    assert _preview(client, headers, bundle_http_server["base"] + "/to-file").status_code == 400


def test_preview_url_rejects_bad_responses_and_oversized_bundles(
    client, login, auth_headers, plugin_env, bundle_http_server, allow_loopback_download, monkeypatch
):
    headers = admin_headers(client, login, auth_headers)
    import hub.plugins_admin as pa

    url = _serve_routes(
        bundle_http_server, "/html", b"<html></html>", headers={"Content-Type": "text/html"}
    )
    assert _preview(client, headers, url).status_code == 400

    url = _serve_routes(
        bundle_http_server, "/notjson", b"not json", headers={"Content-Type": "application/json"}
    )
    assert _preview(client, headers, url).status_code == 400

    url = _serve_routes(bundle_http_server, "/array", b"[]")
    assert _preview(client, headers, url).status_code == 400

    url = _serve_routes(bundle_http_server, "/badbundle", {"name": "only-name"})
    assert _preview(client, headers, url).status_code == 400

    missing = _preview(client, headers, bundle_http_server["base"] + "/missing")
    assert missing.status_code == 400

    monkeypatch.setattr(pa, "MAX_BUNDLE_DOWNLOAD_BYTES", 1024)
    url = _serve_routes(bundle_http_server, "/big", b"{" + b" " * 2048 + b"}")
    assert _preview(client, headers, url).status_code == 413

    url = _serve_routes(
        bundle_http_server, "/big-stream", bytes(2048), headers={"Content-Type": "application/json"}, chunked=True
    )
    assert _preview(client, headers, url).status_code == 413


def test_preview_url_detects_revoked_keys_permissions_and_invalid_signatures(
    client, login, auth_headers, plugin_env, bundle_http_server, allow_loopback_download
):
    headers = admin_headers(client, login, auth_headers)
    bundle, priv, _ = make_bundle(permissions=["network"])

    # Unknown key and no embedded public key -> cannot verify.
    no_pub = dict(bundle)
    no_pub.pop("public_key")
    url = _serve_routes(bundle_http_server, "/no-pub.json", no_pub)
    p = _preview(client, headers, url).json()
    assert p["trust"]["status"] == "unknown"
    assert p["signature_valid"] is False
    assert p["needs"] == {"trust_key": False, "allowlist": True}
    assert p["can_install"] is False
    assert any("未知公钥" in reason for reason in p["blocking_reasons"])

    # Embedded public key does not match the signing key -> rejected.
    rogue = Ed25519PrivateKey.generate()
    mismatch = dict(
        bundle, public_key=base64.b64encode(rogue.public_key().public_bytes_raw()).decode("ascii")
    )
    url = _serve_routes(bundle_http_server, "/mismatch.json", mismatch)
    p = _preview(client, headers, url).json()
    assert p["public_key_matches"] is False
    assert p["signature_valid"] is False and p["can_install"] is False

    # Signature made by a different key while keeping key_id/public_key -> invalid.
    bad_sig = base64.b64encode(
        rogue.sign(
            canonical_signing_payload(
                bundle["name"], bundle["version"], bundle["tree_sha256"], bundle["permissions"]
            )
        )
    ).decode("ascii")
    url = _serve_routes(bundle_http_server, "/bad-sig.json", dict(bundle, signature=bad_sig))
    p = _preview(client, headers, url).json()
    assert p["signature_valid"] is False
    assert p["can_install"] is False
    assert p["needs"]["trust_key"] is False
    assert any("签名校验失败" in reason for reason in p["blocking_reasons"])

    # Trusted key then revoked -> blocked, never auto-revived by preview.
    r = client.post(
        "/api/v1/admin/plugins/trust-keys",
        headers=headers,
        json={"name": "pub", "public_key": bundle["public_key"]},
    )
    assert r.status_code == 201
    assert client.delete(
        f"/api/v1/admin/plugins/trust-keys/{bundle['key_id']}", headers=headers
    ).status_code == 200
    url = _serve_routes(bundle_http_server, "/acme.json", bundle)
    p = _preview(client, headers, url).json()
    assert p["trust"]["status"] == "revoked"
    assert p["signature_valid"] is True
    assert p["can_install"] is False
    assert any("吊销" in reason for reason in p["blocking_reasons"])

    # Fresh key version with permissions wider than an existing allowlist entry.
    b2, _, _ = make_bundle(name="acme-tool", version="0.3.0", permissions=["network", "shell"])
    r = client.post(
        "/api/v1/admin/plugins/trust-keys",
        headers=headers,
        json={"name": "pub2", "public_key": b2["public_key"]},
    )
    assert r.status_code == 201
    r = client.post(
        "/api/v1/admin/plugins/allowlist",
        headers=headers,
        json={
            "name": b2["name"],
            "version": b2["version"],
            "tree_sha256": b2["tree_sha256"],
            "allowed_permissions": ["network"],
        },
    )
    assert r.status_code == 201
    url = _serve_routes(bundle_http_server, "/b2.json", b2)
    p = _preview(client, headers, url).json()
    assert p["trust"]["status"] == "trusted"
    assert p["allowlist"]["matched"] is True
    assert p["allowlist"]["extra_permissions"] == ["shell"]
    assert p["needs"] == {"trust_key": False, "allowlist": False}
    assert p["can_install"] is False
    assert any("权限超出" in reason for reason in p["blocking_reasons"])


def test_preview_url_rejects_tampered_or_unsafe_packages(
    client, login, auth_headers, plugin_env, bundle_http_server, allow_loopback_download
):
    headers = admin_headers(client, login, auth_headers)
    bundle, _, _ = make_bundle()

    tampered = dict(bundle)
    tampered["files"] = {
        **bundle["files"],
        "lib/index.js": base64.b64encode(b"malicious()").decode("ascii"),
    }
    url = _serve_routes(bundle_http_server, "/tampered.json", tampered)
    assert _preview(client, headers, url).status_code == 400

    unsafe = dict(bundle)
    unsafe["files"] = {
        **bundle["files"],
        "../escape.js": base64.b64encode(b"x").decode("ascii"),
    }
    url = _serve_routes(bundle_http_server, "/unsafe.json", unsafe)
    assert _preview(client, headers, url).status_code == 400

    wrong_pkg = dict(bundle)
    wrong_pkg["files"] = {
        **bundle["files"],
        "package.json": base64.b64encode(
            json.dumps({"name": "other-pkg", "version": "0.1.0"}).encode("utf-8")
        ).decode("ascii"),
    }
    url = _serve_routes(bundle_http_server, "/wrong-pkg.json", wrong_pkg)
    assert _preview(client, headers, url).status_code == 400


def _install_linked(client, headers, bundle, url, *, auto_update=True):
    preview = _preview(client, headers, url)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["requested_url"] == url
    r = client.post(
        "/api/v1/admin/plugins/trust-keys",
        headers=headers,
        json={"name": "test-publisher", "public_key": bundle["public_key"]},
    )
    assert r.status_code == 201, r.text
    r = client.post(
        "/api/v1/admin/plugins/allowlist",
        headers=headers,
        json={
            "name": data["name"],
            "version": data["version"],
            "tree_sha256": data["tree_sha256"],
            "allowed_permissions": data["permissions"],
            "note": "link test",
        },
    )
    assert r.status_code == 201, r.text
    payload = {**data["bundle"], "source_url": data["requested_url"], "auto_update": auto_update}
    r = client.post("/api/v1/admin/plugins/install", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return data, r.json()


def _resign_bundle(bundle, priv, *, file_changes=None, permissions=None):
    files = {k: base64.b64decode(v) for k, v in bundle["files"].items()}
    if file_changes:
        files.update(file_changes)
    tree, _entries = compute_tree_sha256(files)
    perms = list(bundle["permissions"] if permissions is None else permissions)
    raw_pub = priv.public_key().public_bytes_raw()
    sig = priv.sign(
        canonical_signing_payload(bundle["name"], bundle["version"], tree, perms)
    )
    return {
        "name": bundle["name"],
        "version": bundle["version"],
        "tree_sha256": tree,
        "permissions": perms,
        "files": {k: base64.b64encode(v).decode("ascii") for k, v in files.items()},
        "signature": base64.b64encode(sig).decode("ascii"),
        "key_id": key_fingerprint(raw_pub),
        "public_key": base64.b64encode(raw_pub).decode("ascii"),
    }


def _overview_install(client, headers, name):
    overview = client.get("/api/v1/admin/plugins", headers=headers).json()
    return next(i for i in overview["installations"] if i["name"] == name)


def test_link_install_records_source_and_settings_validation(
    client, login, auth_headers, plugin_env, bundle_http_server, allow_loopback_download
):
    headers = admin_headers(client, login, auth_headers)
    bundle, _, _ = make_bundle()
    url = _serve_routes(bundle_http_server, "/source.json", bundle)
    preview = _preview(client, headers, url)
    assert preview.status_code == 200, preview.text
    p = preview.json()
    assert p["requested_url"] == url and p["source_url"] == url
    assert p["installed"] is None

    # auto_update without any source URL is rejected before installing.
    client.post(
        "/api/v1/admin/plugins/trust-keys",
        headers=headers,
        json={"name": "pub", "public_key": bundle["public_key"]},
    )
    client.post(
        "/api/v1/admin/plugins/allowlist",
        headers=headers,
        json={
            "name": bundle["name"],
            "version": bundle["version"],
            "tree_sha256": bundle["tree_sha256"],
            "allowed_permissions": [],
        },
    )
    r = client.post(
        "/api/v1/admin/plugins/install",
        headers=headers,
        json={**p["bundle"], "auto_update": True},
    )
    assert r.status_code == 422, r.text

    r = client.post(
        "/api/v1/admin/plugins/install",
        headers=headers,
        json={**p["bundle"], "source_url": url, "auto_update": True},
    )
    assert r.status_code == 200, r.text
    installed = r.json()
    assert installed["source_url"] == url and installed["auto_update"] is True
    row = _overview_install(client, headers, "acme-tool")
    assert row["source_url"] == url and row["auto_update"] is True
    assert row["last_check_status"] == "" and row["available_version"] is None
    assert row["available_permissions"] == []

    # Toggle only.
    r = client.post(
        "/api/v1/admin/plugins/acme-tool/settings",
        headers=headers,
        json={"auto_update": False},
    )
    assert r.status_code == 200 and r.json()["auto_update"] is False
    # Clearing source forces auto_update off; enabling without source is 422.
    r = client.post(
        "/api/v1/admin/plugins/acme-tool/settings",
        headers=headers,
        json={"source_url": ""},
    )
    assert r.status_code == 200 and r.json()["source_url"] == "" and r.json()["auto_update"] is False
    r = client.post(
        "/api/v1/admin/plugins/acme-tool/settings",
        headers=headers,
        json={"auto_update": True},
    )
    assert r.status_code == 422
    for bad in ["file:///etc/passwd", "ftp://example.com/a.json", "http://u:p@example.com/a.json"]:
        r = client.post(
            "/api/v1/admin/plugins/acme-tool/settings",
            headers=headers,
            json={"source_url": bad},
        )
        assert r.status_code == 400, (bad, r.status_code)

    # Restoring source resets check state and never stores the URL in audit.
    checked = client.post("/api/v1/admin/plugins/check-updates", headers=headers, json={}).json()
    assert checked["results"] == []  # no source configured yet
    r = client.post(
        "/api/v1/admin/plugins/acme-tool/settings",
        headers=headers,
        json={"source_url": url + "?token=topsecretvalue", "auto_update": True},
    )
    assert r.status_code == 200 and r.json()["source_url"].endswith("?token=topsecretvalue")
    with SessionLocal() as db:
        audits = db.query(LifecycleAudit).filter(LifecycleAudit.action == "plugin.settings.update").all()
        assert audits
        meta_text = json.dumps([a.metadata_json for a in audits])
        assert "topsecretvalue" not in meta_text
        assert "source_url" not in meta_text


def test_check_updates_auto_upgrades_and_worker_due_logic(
    client, login, auth_headers, plugin_env, bundle_http_server, allow_loopback_download
):
    headers = admin_headers(client, login, auth_headers)
    b1, priv1, _ = make_bundle(version="0.1.0", permissions=["network"])
    url = _serve_routes(bundle_http_server, "/plugin.json", b1)
    _install_linked(client, headers, b1, url, auto_update=True)

    # Same source now serves 0.2.0 signed by the same key; permissions unchanged.
    b2, _, _ = make_bundle(version="0.2.0", permissions=["network"], priv=priv1)
    _serve_routes(bundle_http_server, "/plugin.json", b2)
    r = client.post(
        "/api/v1/admin/plugins/check-updates",
        headers=headers,
        json={"name": "acme-tool"},
    )
    assert r.status_code == 200, r.text
    result = r.json()["results"][0]
    assert result["status"] == "updated" and result["updated"] is True
    assert result["current_version"] == "0.2.0" and result["from_version"] == "0.1.0"

    row = _overview_install(client, headers, "acme-tool")
    assert row["version"] == "0.2.0" and row["previous_version"] == "0.1.0"
    assert row["tree_sha256"] == b2["tree_sha256"]
    assert row["source_url"] == url and row["auto_update"] is True
    assert row["last_check_status"] == "updated" and row["last_check_error"] == ""
    assert row["available_version"] is None and row["available_permissions"] == []
    overview = client.get("/api/v1/admin/plugins", headers=headers).json()
    allow_versions = sorted(a["version"] for a in overview["allowlist"] if a["name"] == "acme-tool")
    assert allow_versions == ["0.1.0", "0.2.0"]
    assert all(
        a["allowed_permissions"] == ["network"] for a in overview["allowlist"] if a["version"] == "0.2.0"
    )
    assert len(overview["trust_keys"]) == 1
    with SessionLocal() as db:
        auto = db.query(LifecycleAudit).filter(LifecycleAudit.action == "plugin.auto_upgrade").all()
        assert len(auto) == 1
        assert auto[0].actor_type == "system" and auto[0].actor_hash is None
        meta_text = json.dumps(auto[0].metadata_json)
        assert "0.2.0" in meta_text and b2["signature"] not in meta_text
        assert url not in meta_text
        auto_allow = [
            a
            for a in db.query(LifecycleAudit).filter(LifecycleAudit.action == "plugin.allowlist.add").all()
            if a.metadata_json.get("auto") is True
        ]
        assert len(auto_allow) == 1
    profile = json.loads(plugin_env["profile_file"].read_text(encoding="utf-8"))
    assert profile["dsh"]["profile"]["bundles"].count("acme-tool") == 1
    assert (
        plugin_env["tmp_path"]
        / "plugin-store"
        / "packages"
        / "acme-tool"
        / "0.2.0"
        / "lib"
        / "index.js"
    ).is_file()

    # Immediate repeat: up_to_date, no extra install/audit.
    r = client.post("/api/v1/admin/plugins/check-updates", headers=headers, json={"name": "acme-tool"})
    assert r.json()["results"][0]["status"] == "up_to_date"
    with SessionLocal() as db:
        assert db.query(LifecycleAudit).filter(LifecycleAudit.action == "plugin.auto_upgrade").count() == 1

    # Worker due logic: default daily interval (86400s) -> not due within it, due after it, skipped when toggle off.
    import hub.plugins_admin as pa

    b3, _, _ = make_bundle(version="0.3.0", permissions=[], priv=priv1)
    _serve_routes(bundle_http_server, "/plugin.json", b3)
    base = datetime.now(timezone.utc)
    assert pa.process_due_plugin_updates(now=base + timedelta(seconds=60)) == []
    assert _overview_install(client, headers, "acme-tool")["version"] == "0.2.0"
    due = pa.process_due_plugin_updates(now=base + timedelta(seconds=86500))
    assert len(due) == 1 and due[0]["status"] == "updated" and due[0]["current_version"] == "0.3.0"
    assert _overview_install(client, headers, "acme-tool")["version"] == "0.3.0"

    r = client.post(
        "/api/v1/admin/plugins/acme-tool/settings",
        headers=headers,
        json={"auto_update": False},
    )
    assert r.status_code == 200
    b4, _, _ = make_bundle(version="0.4.0", permissions=[], priv=priv1)
    _serve_routes(bundle_http_server, "/plugin.json", b4)
    assert pa.process_due_plugin_updates(now=base + timedelta(seconds=173000)) == []
    r = client.post("/api/v1/admin/plugins/check-updates", headers=headers, json={})
    result = next(item for item in r.json()["results"] if item["name"] == "acme-tool")
    assert result["status"] == "update_available" and result["current_version"] == "0.3.0"
    row = _overview_install(client, headers, "acme-tool")
    assert row["version"] == "0.3.0" and row["available_version"] == "0.4.0"
    # Admin explicitly applies the pending update.
    r = client.post("/api/v1/admin/plugins/acme-tool/apply-update", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "updated" and r.json()["current_version"] == "0.4.0"
    assert _overview_install(client, headers, "acme-tool")["version"] == "0.4.0"


def test_auto_update_blocks_permission_expansion_key_change_revoked_downgrade_and_tamper(
    client, login, auth_headers, plugin_env, bundle_http_server, allow_loopback_download
):
    headers = admin_headers(client, login, auth_headers)
    b1, priv_a, _ = make_bundle(version="0.1.0", permissions=["network"])
    url = _serve_routes(bundle_http_server, "/auto-plugin.json", b1)
    _install_linked(client, headers, b1, url, auto_update=True)

    # 1) Permission expansion is blocked and recorded.
    b_wide, _, _ = make_bundle(version="0.2.0", permissions=["network", "shell"], priv=priv_a)
    _serve_routes(bundle_http_server, "/auto-plugin.json", b_wide)
    r = client.post("/api/v1/admin/plugins/check-updates", headers=headers, json={"name": "acme-tool"})
    result = r.json()["results"][0]
    assert result["status"] == "blocked" and "权限超出已批准上限" in result["error"]
    row = _overview_install(client, headers, "acme-tool")
    assert row["version"] == "0.1.0" and row["last_check_status"] == "blocked"
    assert row["available_version"] == "0.2.0"
    assert row["available_permissions"] == ["network", "shell"]
    overview = client.get("/api/v1/admin/plugins", headers=headers).json()
    assert not any(a["version"] == "0.2.0" for a in overview["allowlist"])
    r = client.post("/api/v1/admin/plugins/acme-tool/apply-update", headers=headers)
    assert r.status_code == 409 and "权限超出已批准上限" in r.json()["detail"]
    # Admin confirms manually via allowlist + install (as the confirm card does).
    r = client.post(
        "/api/v1/admin/plugins/allowlist",
        headers=headers,
        json={
            "name": "acme-tool",
            "version": "0.2.0",
            "tree_sha256": b_wide["tree_sha256"],
            "allowed_permissions": ["network", "shell"],
        },
    )
    assert r.status_code == 201
    r = client.post(
        "/api/v1/admin/plugins/install",
        headers=headers,
        json={**{k: b_wide[k] for k in ("name", "version", "tree_sha256", "permissions", "files", "signature", "key_id")}, "source_url": url, "auto_update": True},
    )
    assert r.status_code == 200, r.text
    assert _overview_install(client, headers, "acme-tool")["version"] == "0.2.0"

    # 2) Different trusted signing key -> blocked, not auto-installed.
    b32, priv_b, _ = make_bundle(version="0.3.0", permissions=["network"])
    r = client.post(
        "/api/v1/admin/plugins/trust-keys",
        headers=headers,
        json={"name": "other-pub", "public_key": b32["public_key"]},
    )
    assert r.status_code == 201
    _serve_routes(bundle_http_server, "/auto-plugin.json", b32)
    r = client.post("/api/v1/admin/plugins/check-updates", headers=headers, json={"name": "acme-tool"})
    result = r.json()["results"][0]
    assert result["status"] == "blocked" and "签名公钥与当前安装不一致" in result["error"]
    assert _overview_install(client, headers, "acme-tool")["version"] == "0.2.0"

    # 3) Revoked signing key -> blocked (even with a valid signature).
    b3, _, _ = make_bundle(version="0.3.0", permissions=["network"], priv=priv_a)
    _serve_routes(bundle_http_server, "/auto-plugin.json", b3)
    assert (
        client.delete(
            f"/api/v1/admin/plugins/trust-keys/{b1['key_id']}", headers=headers
        ).status_code
        == 200
    )
    r = client.post("/api/v1/admin/plugins/check-updates", headers=headers, json={"name": "acme-tool"})
    result = r.json()["results"][0]
    assert result["status"] == "blocked" and "吊销" in result["error"]
    assert _overview_install(client, headers, "acme-tool")["version"] == "0.2.0"
    # Revive key A, allowlist 0.3.0 and install it manually for the next checks.
    assert (
        client.post(
            "/api/v1/admin/plugins/trust-keys",
            headers=headers,
            json={"name": "test-publisher", "public_key": b1["public_key"]},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/v1/admin/plugins/allowlist",
            headers=headers,
            json={
                "name": "acme-tool",
                "version": "0.3.0",
                "tree_sha256": b3["tree_sha256"],
                "allowed_permissions": ["network"],
            },
        ).status_code
        == 201
    )
    r = client.post(
        "/api/v1/admin/plugins/install",
        headers=headers,
        json={**{k: b3[k] for k in ("name", "version", "tree_sha256", "permissions", "files", "signature", "key_id")}, "source_url": url, "auto_update": True},
    )
    assert r.status_code == 200, r.text
    assert _overview_install(client, headers, "acme-tool")["version"] == "0.3.0"

    # 4) Candidate lower than installed -> blocked downgrade.
    b2_old, _, _ = make_bundle(version="0.2.0", permissions=["network"], priv=priv_a)
    _serve_routes(bundle_http_server, "/auto-plugin.json", b2_old)
    r = client.post("/api/v1/admin/plugins/check-updates", headers=headers, json={"name": "acme-tool"})
    result = r.json()["results"][0]
    assert result["status"] == "blocked" and "低于当前已安装版本" in result["error"]
    assert _overview_install(client, headers, "acme-tool")["version"] == "0.3.0"

    # 5) Same version, changed tree -> blocked.
    b3_changed = _resign_bundle(
        b3,
        priv_a,
        file_changes={"lib/index.js": b"export const apply = () => 'changed';\n"},
    )
    _serve_routes(bundle_http_server, "/auto-plugin.json", b3_changed)
    r = client.post("/api/v1/admin/plugins/check-updates", headers=headers, json={"name": "acme-tool"})
    result = r.json()["results"][0]
    assert result["status"] == "blocked" and "同一版本内容发生变化" in result["error"]
    assert _overview_install(client, headers, "acme-tool")["version"] == "0.3.0"

    # 6) Bad signature on a newer version -> blocked.
    b4, _, _ = make_bundle(version="0.4.0", permissions=["network"], priv=priv_a)
    b4_bad = dict(b4, signature=base64.b64encode(b"\x00" * 64).decode("ascii"))
    _serve_routes(bundle_http_server, "/auto-plugin.json", b4_bad)
    r = client.post("/api/v1/admin/plugins/check-updates", headers=headers, json={"name": "acme-tool"})
    result = r.json()["results"][0]
    assert result["status"] == "blocked" and "签名校验失败" in result["error"]
    assert _overview_install(client, headers, "acme-tool")["version"] == "0.3.0"

    # 7) Wrong package name at source -> blocked.
    other, _, _ = make_bundle(name="other-tool", version="0.4.0", permissions=["network"], priv=priv_a)
    _serve_routes(bundle_http_server, "/auto-plugin.json", other)
    r = client.post("/api/v1/admin/plugins/check-updates", headers=headers, json={"name": "acme-tool"})
    result = r.json()["results"][0]
    assert result["status"] == "blocked" and "包名与已安装插件不一致" in result["error"]

    # 8) Download/parse failure -> error status, installed version untouched.
    _serve_routes(
        bundle_http_server, "/auto-plugin.json", b"<html></html>", headers={"Content-Type": "text/html"}
    )
    r = client.post("/api/v1/admin/plugins/check-updates", headers=headers, json={"name": "acme-tool"})
    result = r.json()["results"][0]
    assert result["status"] == "error"
    row = _overview_install(client, headers, "acme-tool")
    assert row["version"] == "0.3.0" and row["last_check_status"] == "error"
    assert row["last_check_error"]
    assert row["available_version"] is None
    r = client.post("/api/v1/admin/plugins/acme-tool/apply-update", headers=headers)
    assert r.status_code == 409
