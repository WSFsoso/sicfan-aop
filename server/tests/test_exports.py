import io
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hub.config import get_settings
from hub.database import SessionLocal
from hub.exports import export_root
from hub.models import ExportJob


def _wait_ready(client, headers, job_id, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(f"/api/v1/account/exports/{job_id}", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        if body["status"] in ("ready", "failed"):
            return body
        time.sleep(0.05)
    raise AssertionError("export job did not finish in time")


def test_export_job_encrypts_at_rest_and_downloads_once(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    make_user(username="other", role="member")
    headers = auth_headers(login(username="member"))
    other_headers = auth_headers(login(username="other"))
    settings = get_settings()
    workspace = Path(settings.workspace_root) / "member"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "notes.md").write_text("export payload", encoding="utf-8")

    created = client.post("/api/v1/account/exports", headers=headers)
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]
    ready = _wait_ready(client, headers, job_id)
    assert ready["status"] == "ready", ready
    assert ready["downloadable"] is True
    assert ready["bytes"] > 0
    assert ready["expires_at"] is not None

    object_path = export_root(settings) / f"{job_id}.zip.enc"
    assert object_path.is_file()
    raw = object_path.read_bytes()
    assert raw.startswith(b"AOPBKV1\n")
    assert b"export payload" not in raw
    assert b"member" not in raw

    listed = client.get("/api/v1/account/exports", headers=headers)
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == job_id
    assert client.get(f"/api/v1/account/exports/{job_id}", headers=other_headers).status_code == 404
    assert (
        client.get(
            f"/api/v1/account/exports/{job_id}/download", headers=other_headers
        ).status_code
        == 404
    )

    download = client.get(f"/api/v1/account/exports/{job_id}/download", headers=headers)
    assert download.status_code == 200, download.text
    assert download.headers["content-type"] == "application/zip"
    assert "aop-export-member.zip" in download.headers["content-disposition"]
    assert "no-store" in download.headers["cache-control"]
    assert not object_path.exists()
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        names = set(archive.namelist())
        assert "manifest.json" in names
        assert "workspace/notes.md" in names
        assert archive.read("workspace/notes.md") == b"export payload"

    replay = client.get(f"/api/v1/account/exports/{job_id}/download", headers=headers)
    assert replay.status_code == 410
    after = client.get(f"/api/v1/account/exports/{job_id}", headers=headers).json()
    assert after["status"] == "downloaded"
    assert after["downloadable"] is False


def test_export_job_expires_and_blocks_download(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    created = client.post("/api/v1/account/exports", headers=headers)
    job_id = created.json()["id"]
    ready = _wait_ready(client, headers, job_id)
    assert ready["status"] == "ready", ready
    with SessionLocal() as db:
        job = db.get(ExportJob, job_id)
        job.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.commit()
    blocked = client.get(f"/api/v1/account/exports/{job_id}/download", headers=headers)
    assert blocked.status_code == 410
    assert "expired" in blocked.json()["detail"].lower()
    after = client.get(f"/api/v1/account/exports/{job_id}", headers=headers).json()
    assert after["status"] == "expired"
    assert not (export_root(get_settings()) / f"{job_id}.zip.enc").exists()


def test_export_jobs_require_authentication(client, make_user):
    make_user()
    assert client.post("/api/v1/account/exports").status_code == 401
    assert client.get("/api/v1/account/exports").status_code == 401
    assert client.get("/api/v1/account/exports/whatever/download").status_code == 401
