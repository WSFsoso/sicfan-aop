import io
import json
import zipfile
from pathlib import Path

from hub.config import get_settings


def test_user_export_is_owner_scoped_and_excludes_secrets(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="exporter", role="member")
    make_user(username="other", role="member")
    tokens = login(username="exporter")

    settings = get_settings()
    home = Path(settings.dsh_home_root) / "exporter"
    workspace = Path(settings.workspace_root) / "exporter"
    home.mkdir(parents=True)
    workspace.mkdir(parents=True)
    (home / "session.json").write_text('{"owner":"exporter"}', encoding="utf-8")
    (home / ".credentials.yaml").write_text("version: 1\nrefs:\n  DEEPSEEK_API_KEY: secret\n", encoding="utf-8")
    (workspace / "notes.md").write_text("my private notes", encoding="utf-8")
    other_home = Path(settings.dsh_home_root) / "other"
    other_home.mkdir(parents=True)
    (other_home / "other.txt").write_text("other user data", encoding="utf-8")

    assert client.get("/api/v1/account/export").status_code == 401
    response = client.get("/api/v1/account/export", headers=auth_headers(tokens))
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = set(archive.namelist())
        assert "account/profile.json" in names
        assert "dsh-home/session.json" in names
        assert "workspace/notes.md" in names
        assert "manifest.json" in names
        assert "dsh-home/.credentials.yaml" not in names
        assert not any("other" in name for name in names)
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["format"] == "aop-user-export-v1"
        assert manifest["excluded"]
        assert archive.read("workspace/notes.md") == b"my private notes"
