import base64
import io
import zipfile

from hub.config import get_settings
from hub.knowledge import query_terms, split_chunks


def _content() -> str:
    return (
        "数学建模竞赛论文写作指南 guide\n"
        + "摘要、问题分析、模型假设与符号说明。\n" * 30
        + "关键词：层次分析法 评价模型 灵敏度分析\n"
        + "额外的正文内容用于切块测试。" * 200
    )


def _upload(client, headers, **overrides):
    payload = {
        "title": "数学建模写作规范",
        "filename": "guide.md",
        "content": _content(),
        "mime_type": "text/markdown",
    }
    payload.update(overrides)
    return client.post("/api/v1/knowledge/documents", headers=headers, json=payload)


def test_chunking_and_query_terms_are_deterministic():
    text = "甲" * 250 + "乙" * 250
    chunks = split_chunks(text, chunk_chars=200, overlap=20)
    assert len(chunks) >= 3
    assert chunks[0].startswith("甲")
    assert chunks[0][-20:] == chunks[1][:20]
    assert split_chunks("   \n  ", 1200, 120) == []
    assert query_terms("guide 层次分析法") == ["guide", "层次", "次分", "分析", "析法"]
    assert query_terms("!") == []


def test_knowledge_upload_chunk_search_and_delete(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    make_user(username="other", role="member")
    headers = auth_headers(login(username="member"))
    other_headers = auth_headers(login(username="other"))

    created = _upload(client, headers)
    assert created.status_code == 201, created.text
    document = created.json()
    assert document["title"] == "数学建模写作规范"
    assert document["filename"] == "guide.md"
    assert document["chunk_count"] >= 2
    assert document["status"] == "ready"
    assert document["size_bytes"] == len(_content().encode("utf-8"))

    listed = client.get("/api/v1/knowledge/documents", headers=headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [document["id"]]

    fetched = client.get(f"/api/v1/knowledge/documents/{document['id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == document["id"]

    chunk = client.get(
        f"/api/v1/knowledge/documents/{document['id']}/chunks/0", headers=headers
    )
    assert chunk.status_code == 200, chunk.text
    assert chunk.json()["chunk_index"] == 0
    assert "数学建模" in chunk.json()["content"]
    missing_chunk = client.get(
        f"/api/v1/knowledge/documents/{document['id']}/chunks/99", headers=headers
    )
    assert missing_chunk.status_code == 404

    search = client.post(
        "/api/v1/knowledge/search",
        headers=headers,
        json={"query": "层次分析法", "top_k": 3},
    )
    assert search.status_code == 200, search.text
    body = search.json()
    assert body["query"] == "层次分析法"
    assert body["results"], body
    top = body["results"][0]
    assert top["document_id"] == document["id"]
    assert top["title"] == "数学建模写作规范"
    assert top["chunk_index"] == 0
    assert top["score"] > 0
    assert "分析" in top["snippet"]
    assert len(body["results"]) <= 3

    english = client.post(
        "/api/v1/knowledge/search",
        headers=headers,
        json={"query": "guide", "document_id": document["id"]},
    )
    assert english.status_code == 200, english.text
    assert english.json()["results"][0]["document_id"] == document["id"]

    no_hit = client.post(
        "/api/v1/knowledge/search", headers=headers, json={"query": "zzzzzz"}
    )
    assert no_hit.status_code == 200
    assert no_hit.json()["results"] == []

    other_it = client.post(
        "/api/v1/knowledge/documents",
        headers=other_headers,
        json={"title": "隔离文档", "filename": "other.txt", "content": "层次分析法"},
    )
    assert other_it.status_code == 201
    assert (
        client.get(
            f"/api/v1/knowledge/documents/{document['id']}", headers=other_headers
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/knowledge/documents/{document['id']}/chunks/0",
            headers=other_headers,
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/knowledge/documents/{document['id']}", headers=other_headers
        ).status_code
        == 404
    )
    other_list = client.get("/api/v1/knowledge/documents", headers=other_headers).json()
    assert [item["title"] for item in other_list] == ["隔离文档"]
    other_search = client.post(
        "/api/v1/knowledge/search",
        headers=other_headers,
        json={"query": "层次分析法"},
    ).json()
    assert all(item["document_id"] == other_it.json()["id"] for item in other_search["results"])

    deleted = client.delete(
        f"/api/v1/knowledge/documents/{document['id']}", headers=headers
    )
    assert deleted.status_code == 204, deleted.text
    assert client.get("/api/v1/knowledge/documents", headers=headers).json() == []
    assert (
        client.get(
            f"/api/v1/knowledge/documents/{document['id']}", headers=headers
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/knowledge/search", headers=headers, json={"query": "层次分析法"}
        ).json()["results"]
        == []
    )


def test_knowledge_rejects_unsupported_formats_and_empty_content(
    client, make_user, login, auth_headers
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))

    pdf = _upload(client, headers, filename="paper.rtf")
    assert pdf.status_code == 415, pdf.text
    assert "Unsupported document type" in pdf.json()["detail"]

    docx_mime = _upload(client, headers, filename="paper.txt", mime_type="application/msword")
    assert docx_mime.status_code == 415, docx_mime.text

    empty = _upload(client, headers, content="   \n\t ")
    assert empty.status_code == 422, empty.text

    unsupported_query = client.post(
        "/api/v1/knowledge/search", headers=headers, json={"query": "", "top_k": 0}
    )
    assert unsupported_query.status_code == 422

    assert client.get("/api/v1/knowledge/documents").status_code == 401
    assert (
        client.post(
            "/api/v1/knowledge/documents",
            json={"title": "x", "content": "y"},
        ).status_code
        == 401
    )


def test_knowledge_enforces_document_and_user_quotas(
    client, make_user, login, auth_headers, monkeypatch
):
    settings = get_settings()
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))

    monkeypatch.setattr(settings, "knowledge_max_document_bytes", 100)
    too_big = _upload(client, headers, content="x" * 150)
    assert too_big.status_code == 413, too_big.text

    monkeypatch.setattr(settings, "knowledge_max_document_bytes", 10_000)
    monkeypatch.setattr(settings, "knowledge_max_bytes_per_user", 300)
    first = _upload(client, headers, content="a" * 200)
    assert first.status_code == 201, first.text
    second = _upload(client, headers, content="b" * 200)
    assert second.status_code == 413, second.text
    assert "quota" in second.json()["detail"].lower()

    usage = client.get("/api/v1/knowledge/usage", headers=headers)
    assert usage.status_code == 200, usage.text
    assert usage.json() == {
        "documents": 1,
        "bytes": 200,
        "quota_bytes": 300,
        "remaining_bytes": 100,
    }
    assert client.get("/api/v1/knowledge/usage").status_code == 401


def test_knowledge_usage_reports_totals(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))

    empty = client.get("/api/v1/knowledge/usage", headers=headers)
    assert empty.status_code == 200
    assert empty.json()["documents"] == 0
    assert empty.json()["bytes"] == 0

    content = _content()
    created = _upload(client, headers, content=content)
    assert created.status_code == 201, created.text
    usage = client.get("/api/v1/knowledge/usage", headers=headers).json()
    assert usage["documents"] == 1
    assert usage["bytes"] == len(content.encode("utf-8"))
    assert usage["quota_bytes"] == get_settings().knowledge_max_bytes_per_user
    assert usage["remaining_bytes"] == usage["quota_bytes"] - usage["bytes"]


def _docx_bytes(text: str) -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>"
        f"{text}"
        "</w:t></w:r></w:p></w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)
    return buffer.getvalue()


def _pdf_bytes(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n"
    ).encode("ascii")
    return bytes(out)


def test_knowledge_accepts_base64_docx_and_pdf_text(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))

    docx = _upload(
        client,
        headers,
        title="Word 规范",
        filename="guide.docx",
        content="",
        content_base64=base64.b64encode(_docx_bytes("层次分析法 DOCX 关键词")).decode("ascii"),
        mime_type=None,
    )
    assert docx.status_code == 201, docx.text
    assert docx.json()["chunk_count"] == 1
    chunk = client.get(
        f"/api/v1/knowledge/documents/{docx.json()['id']}/chunks/0", headers=headers
    )
    assert "层次分析法 DOCX 关键词" in chunk.json()["content"]

    pdf = _upload(
        client,
        headers,
        title="PDF 资料",
        filename="paper.pdf",
        content="",
        content_base64=base64.b64encode(_pdf_bytes("Knowledge PDF smoke")).decode("ascii"),
        mime_type=None,
    )
    assert pdf.status_code == 201, pdf.text
    search = client.post(
        "/api/v1/knowledge/search", headers=headers, json={"query": "PDF smoke"}
    )
    assert search.status_code == 200, search.text
    hits = search.json()["results"]
    assert any(hit["document_id"] == pdf.json()["id"] for hit in hits), hits

    malformed = _upload(client, headers, content="", content_base64="not-base64!!", filename="bad.txt")
    assert malformed.status_code == 422, malformed.text

    binary_as_text = _upload(client, headers, filename="raw.pdf", content="plain text")
    assert binary_as_text.status_code == 422, binary_as_text.text
    assert "content_base64" in binary_as_text.json()["detail"]

    bad_docx = _upload(
        client,
        headers,
        title="坏文档",
        filename="broken.docx",
        content="",
        content_base64=base64.b64encode(b"not a zip").decode("ascii"),
    )
    assert bad_docx.status_code == 422, bad_docx.text
