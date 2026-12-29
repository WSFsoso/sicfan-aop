import httpx

from hub import rag
from hub.config import get_settings

TEXT = (
    "数学建模竞赛论文写作指南 guide\n"
    + "摘要、问题分析、模型假设与符号说明。\n" * 20
    + "关键词：层次分析法 评价模型 灵敏度分析\n"
    + "额外的正文内容用于切块测试。" * 120
)


def _upload(client, headers, **overrides):
    payload = {
        "title": "数学建模写作规范",
        "filename": "guide.md",
        "content": TEXT,
        "mime_type": "text/markdown",
    }
    payload.update(overrides)
    response = client.post("/api/v1/knowledge/documents", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _enable_rag(monkeypatch, mode="full"):
    settings = get_settings()
    monkeypatch.setattr(settings, "knowledge_rag_mode", mode)
    monkeypatch.setattr(settings, "knowledge_rag_url", "http://rag.test")
    return settings


def test_search_reports_keyword_mode_by_default(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    document = _upload(client, headers)
    response = client.post(
        "/api/v1/knowledge/search", headers=headers, json={"query": "层次分析法", "top_k": 3}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "keyword"
    assert body["results"] and body["results"][0]["document_id"] == document["id"]


def test_rag_mode_mirrors_document_and_merges_owned_candidates(
    client, make_user, login, auth_headers, monkeypatch
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    _enable_rag(monkeypatch, mode="full")
    calls: list[tuple[str, dict]] = []

    def fake_post(url, payload, headers, timeout):
        calls.append((url, payload))
        if url.endswith("/index"):
            return {"indexed": len(payload["chunks"])}
        assert url.endswith("/search")
        assert payload["mode"] == "full"
        return {
            "results": [
                {"document_id": "unknown-doc", "chunk_index": 0, "score": 0.99},
                {"document_id": payload["_expected_doc"], "chunk_index": 1, "score": 0.91},
            ]
        }

    monkeypatch.setattr(rag, "_post_json", fake_post)
    monkeypatch.setattr(rag, "_delete", lambda url, headers, timeout: None)

    document = _upload(client, headers)
    index_call = calls[0]
    assert index_call[0] == "http://rag.test/index"
    assert index_call[1]["document_id"] == document["id"]
    assert len(index_call[1]["chunks"]) == document["chunk_count"]
    assert index_call[1]["chunks"][0] == {"chunk_index": 0, "content": index_call[1]["chunks"][0]["content"]}

    # Re-stub search now that the document id is known.
    def fake_post_with_doc(url, payload, headers, timeout):
        payload = {**payload, "_expected_doc": document["id"]}
        return fake_post(url, payload, headers, timeout)

    monkeypatch.setattr(rag, "_post_json", fake_post_with_doc)
    response = client.post(
        "/api/v1/knowledge/search", headers=headers, json={"query": "灵敏度分析", "top_k": 5}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "full"
    assert len(body["results"]) == 1
    top = body["results"][0]
    assert top["document_id"] == document["id"]
    assert top["chunk_index"] == 1
    assert top["score"] == 0.91
    assert top["title"] == "数学建模写作规范"
    assert top["snippet"]

    deleted = client.delete(f"/api/v1/knowledge/documents/{document['id']}", headers=headers)
    assert deleted.status_code == 204


def test_rag_failure_falls_back_to_keyword_on_upload_search_and_delete(
    client, make_user, login, auth_headers, monkeypatch
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    _enable_rag(monkeypatch, mode="hybrid")

    def boom(*args, **kwargs):
        raise httpx.ConnectError("service down")

    monkeypatch.setattr(rag, "_post_json", boom)
    monkeypatch.setattr(rag, "_delete", boom)

    document = _upload(client, headers)  # index sync failure must not fail the upload
    response = client.post(
        "/api/v1/knowledge/search", headers=headers, json={"query": "层次分析法", "top_k": 3}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "keyword"
    assert body["results"] and body["results"][0]["document_id"] == document["id"]

    deleted = client.delete(f"/api/v1/knowledge/documents/{document['id']}", headers=headers)
    assert deleted.status_code == 204


def test_rag_candidates_from_other_owners_are_discarded(
    client, make_user, login, auth_headers, monkeypatch
):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    make_user(username="other", role="member")
    member_headers = auth_headers(login(username="member"))
    other_headers = auth_headers(login(username="other"))
    _enable_rag(monkeypatch, mode="full")

    other_document = _upload(client, other_headers, title="别人的文档")

    def fake_post(url, payload, headers, timeout):
        if url.endswith("/index"):
            return {}
        # Service compromised/confused: returns the other user's document id.
        return {"results": [{"document_id": other_document["id"], "chunk_index": 0, "score": 0.99}]}

    monkeypatch.setattr(rag, "_post_json", fake_post)
    response = client.post(
        "/api/v1/knowledge/search", headers=member_headers, json={"query": "层次分析法", "top_k": 3}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["results"] == []
    assert body["mode"] == "keyword"


def test_rag_index_sync_is_skipped_in_keyword_mode(monkeypatch):
    settings = get_settings()
    called = []
    monkeypatch.setattr(rag, "_post_json", lambda *a, **k: called.append(1) or {})
    assert rag.enabled(settings) is False
    assert rag.index_document(
        settings, owner_id="u1", document_id="d1", title="t", chunks=[(0, "x")]
    ) is False
    assert rag.delete_document(settings, owner_id="u1", document_id="d1") is False
    assert called == []

    monkeypatch.setattr(settings, "knowledge_rag_mode", "full")
    monkeypatch.setattr(settings, "knowledge_rag_url", "")
    assert rag.enabled(settings) is False
