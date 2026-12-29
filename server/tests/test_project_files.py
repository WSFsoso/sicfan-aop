import base64
import io
import os
import zipfile
from pathlib import Path

from hub.database import SessionLocal
from hub.models import Project


def _workspace_root() -> Path:
    return Path(os.environ["HUB_WORKSPACE_ROOT"])


def _zip_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _auth(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def _project_dir(project_id: str) -> Path:
    with SessionLocal() as db:
        project = db.get(Project, project_id)
        assert project is not None
        return Path(project.workspace_path)


def _create_project(client, headers, name="Demo Project", description="desc"):
    response = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": name, "description": description, "workspace_path": "/tmp/should-be-ignored"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_project_directory_is_allocated_and_initialised(client, make_user, login):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = _auth(login(username="member"))
    project = _create_project(client, headers, name="My Demo")
    assert "workspace_path" not in project
    assert "workspace_path" not in client.get("/api/v1/projects", headers=headers).json()[0]
    assert "workspace_path" not in client.get(f"/api/v1/projects/{project['id']}", headers=headers).json()

    directory = _project_dir(project["id"])
    user_root = _workspace_root() / "member"
    assert directory.is_dir()
    assert user_root in directory.parents
    assert directory.parent == user_root / "projects"
    assert directory.name.startswith("my-demo-")
    assert (directory / "README.md").is_file()
    assert "My Demo" in (directory / "README.md").read_text(encoding="utf-8")

    listed = client.get(f"/api/v1/projects/{project['id']}/files", headers=headers)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["path"] == ""
    assert [entry["name"] for entry in body["entries"]] == ["README.md"]
    assert body["entries"][0]["kind"] == "file"

    patched = client.patch(
        f"/api/v1/projects/{project['id']}",
        headers=headers,
        json={"workspace_path": "/tmp/moved"},
    )
    assert patched.status_code == 422


def test_project_import_zip_and_reject_unsafe_archives(client, make_user, login):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = _auth(login(username="member"))
    raw = _zip_bytes(
        {
            "README.md": b"# Imported\n",
            "src/app.py": b"print('hi')\n",
            "docs/": b"",
            "文档.txt": "中文内容".encode("utf-8"),
        }
    )
    response = client.post(
        "/api/v1/projects/import",
        headers=headers,
        json={
            "name": "Imported",
            "description": "from zip",
            "archive_name": "sample.zip",
            "archive_base64": base64.b64encode(raw).decode(),
        },
    )
    assert response.status_code == 201, response.text
    project = response.json()
    directory = _project_dir(project["id"])
    assert (directory / "src" / "app.py").read_text(encoding="utf-8") == "print('hi')\n"
    assert (directory / "文档.txt").read_text(encoding="utf-8") == "中文内容"
    assert (directory / "docs").is_dir()

    malicious = _zip_bytes({"../escape.txt": b"nope"})
    rejected = client.post(
        "/api/v1/projects/import",
        headers=headers,
        json={
            "name": "Evil",
            "description": "",
            "archive_name": "evil.zip",
            "archive_base64": base64.b64encode(malicious).decode(),
        },
    )
    assert rejected.status_code == 422
    assert ".." in rejected.json()["detail"]
    assert not (directory.parent / "escape.txt").exists()
    assert not (directory.parent.parent / "escape.txt").exists()
    names = [item["name"] for item in client.get("/api/v1/projects", headers=headers).json()]
    assert names == ["Imported"]

    unsupported = client.post(
        "/api/v1/projects/import",
        headers=headers,
        json={
            "name": "Bad Format",
            "description": "",
            "archive_name": "sample.rar",
            "archive_base64": base64.b64encode(b"rar").decode(),
        },
    )
    assert unsupported.status_code == 422
    assert "zip" in unsupported.json()["detail"]


def test_project_file_operations_and_path_confinement(client, make_user, login):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    make_user(username="other", role="member")
    headers = _auth(login(username="member"))
    other_headers = _auth(login(username="other"))
    project = _create_project(client, headers)
    project_id = project["id"]
    directory = _project_dir(project_id)

    uploaded = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        headers={**headers, "Content-Type": "application/octet-stream"},
        params={"dir": "", "name": "hello.txt"},
        content=b"hello world",
    )
    assert uploaded.status_code == 201, uploaded.text
    assert (directory / "hello.txt").read_bytes() == b"hello world"

    nested = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        headers={**headers, "Content-Type": "application/octet-stream"},
        params={"dir": "src/lib", "name": "a.txt"},
        content=b"nested",
    )
    assert nested.status_code == 201, nested.text
    assert (directory / "src" / "lib" / "a.txt").is_file()

    folder = client.post(
        f"/api/v1/projects/{project_id}/files/folder",
        headers=headers,
        json={"path": "notes"},
    )
    assert folder.status_code == 201, folder.text

    moved = client.post(
        f"/api/v1/projects/{project_id}/files/move",
        headers=headers,
        json={"path": "hello.txt", "destination": "notes/hi.txt"},
    )
    assert moved.status_code == 200, moved.text
    assert not (directory / "hello.txt").exists()
    assert (directory / "notes" / "hi.txt").is_file()

    downloaded = client.get(
        f"/api/v1/projects/{project_id}/files/download",
        headers=headers,
        params={"path": "notes/hi.txt"},
    )
    assert downloaded.status_code == 200
    assert downloaded.content == b"hello world"

    listed = client.get(
        f"/api/v1/projects/{project_id}/files",
        headers=headers,
        params={"path": "notes"},
    )
    assert listed.status_code == 200
    assert [entry["name"] for entry in listed.json()["entries"]] == ["hi.txt"]

    deleted = client.delete(
        f"/api/v1/projects/{project_id}/files",
        headers=headers,
        params={"path": "src"},
    )
    assert deleted.status_code == 204
    assert not (directory / "src").exists()

    for path in ("../", "../../etc", "/etc/passwd"):
        bad = client.get(
            f"/api/v1/projects/{project_id}/files",
            headers=headers,
            params={"path": path},
        )
        assert bad.status_code == 400, (path, bad.text)
    bad_name = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        headers={**headers, "Content-Type": "application/octet-stream"},
        params={"dir": "", "name": "../evil.txt"},
        content=b"x",
    )
    assert bad_name.status_code in (400, 422)
    bad_move = client.post(
        f"/api/v1/projects/{project_id}/files/move",
        headers=headers,
        json={"path": "notes/hi.txt", "destination": "../outside.txt"},
    )
    assert bad_move.status_code == 400
    assert not (directory.parent / "outside.txt").exists()

    assert (
        client.get(f"/api/v1/projects/{project_id}/files", headers=other_headers).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/projects/{project_id}/files",
            headers=other_headers,
            params={"path": "README.md"},
        ).status_code
        == 404
    )

    # Legacy rows pointing outside the managed workspace are refused.
    from sqlalchemy import select

    from hub.models import User

    with SessionLocal() as db:
        member = db.scalar(select(User).where(User.username == "member"))
        legacy = Project(
            owner_id=member.id,
            name="Legacy",
            description="",
            workspace_path=str(directory.parent.parent.parent),
        )
        db.add(legacy)
        db.commit()
        legacy_id = legacy.id
    refused = client.get(f"/api/v1/projects/{legacy_id}/files", headers=headers)
    assert refused.status_code == 409


def test_project_import_tar_gz_and_reject_symlink(client, make_user, login):
    import tarfile

    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = _auth(login(username="member"))

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        data = b"tar content\n"
        info = tarfile.TarInfo("pkg/readme.txt")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    response = client.post(
        "/api/v1/projects/import",
        headers=headers,
        json={
            "name": "Tar Project",
            "description": "",
            "archive_name": "sample.tar.gz",
            "archive_base64": base64.b64encode(buffer.getvalue()).decode(),
        },
    )
    assert response.status_code == 201, response.text
    directory = _project_dir(response.json()["id"])
    assert (directory / "pkg" / "readme.txt").read_text(encoding="utf-8") == "tar content\n"

    evil_buffer = io.BytesIO()
    with tarfile.open(fileobj=evil_buffer, mode="w:gz") as archive:
        link = tarfile.TarInfo("pkg/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        archive.addfile(link)
    rejected = client.post(
        "/api/v1/projects/import",
        headers=headers,
        json={
            "name": "Tar Link",
            "description": "",
            "archive_name": "evil.tar.gz",
            "archive_base64": base64.b64encode(evil_buffer.getvalue()).decode(),
        },
    )
    assert rejected.status_code == 422
    assert "链接" in rejected.json()["detail"]


def test_project_import_tar_gz_and_reject_symlink(client, make_user, login):
    import tarfile

    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = _auth(login(username="member"))

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        data = b"tar content\n"
        info = tarfile.TarInfo("pkg/readme.txt")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    response = client.post(
        "/api/v1/projects/import",
        headers=headers,
        json={
            "name": "Tar Project",
            "description": "",
            "archive_name": "sample.tar.gz",
            "archive_base64": base64.b64encode(buffer.getvalue()).decode(),
        },
    )
    assert response.status_code == 201, response.text
    directory = _project_dir(response.json()["id"])
    assert (directory / "pkg" / "readme.txt").read_text(encoding="utf-8") == "tar content\n"

    evil_buffer = io.BytesIO()
    with tarfile.open(fileobj=evil_buffer, mode="w:gz") as archive:
        link = tarfile.TarInfo("pkg/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        archive.addfile(link)
    rejected = client.post(
        "/api/v1/projects/import",
        headers=headers,
        json={
            "name": "Tar Link",
            "description": "",
            "archive_name": "evil.tar.gz",
            "archive_base64": base64.b64encode(evil_buffer.getvalue()).decode(),
        },
    )
    assert rejected.status_code == 422
    assert "链接" in rejected.json()["detail"]
