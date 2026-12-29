from __future__ import annotations

from hub.llm import LLMUnavailable

CONTENT = "数学建模论文摘要需要写清楚模型假设与灵敏度分析。" * 6


def _setup(client, make_user, login, auth_headers):
    make_user(username="admin", role="admin")
    make_user(username="member", role="member")
    headers = auth_headers(login(username="member"))
    created = client.post(
        "/api/v1/knowledge/documents",
        headers=headers,
        json={
            "title": "数学建模写作规范",
            "filename": "guide.md",
            "content": CONTENT,
            "mime_type": "text/markdown",
        },
    )
    assert created.status_code == 201, created.text
    return headers, created.json()


def test_answer_validates_citations(client, make_user, login, auth_headers, monkeypatch):
    seen: dict = {}

    async def fake(messages, *, api_key=None, base_url=None):
        seen["messages"] = messages
        return (
            "摘要应包含模型假设与灵敏度分析 [数学建模写作规范 #0]。",
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        )

    monkeypatch.setattr("hub.knowledge.complete_chat_detailed", fake)
    headers, document = _setup(client, make_user, login, auth_headers)

    response = client.post(
        "/api/v1/knowledge/answer",
        headers=headers,
        json={"query": "论文摘要需要写什么"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["citations"] == [{"title": "数学建模写作规范", "chunk_index": 0}]
    assert data["invalid_citations"] == []
    assert data["citations_valid"] is True
    assert data["references"][0]["document_id"] == document["id"]
    assert data["usage"]["total_tokens"] == 15
    user_prompt = seen["messages"][1]["content"]
    assert "资料 1" in user_prompt
    assert "标题：数学建模写作规范" in user_prompt
    assert "分块号：#0" in user_prompt


def test_answer_flags_unknown_citations(client, make_user, login, auth_headers, monkeypatch):
    async def fake(messages, *, api_key=None, base_url=None):
        return "答案是 42 [不存在的文档 #7]，并混入 [数学建模写作规范 #0]。", {}

    monkeypatch.setattr("hub.knowledge.complete_chat_detailed", fake)
    headers, _document = _setup(client, make_user, login, auth_headers)

    response = client.post(
        "/api/v1/knowledge/answer",
        headers=headers,
        json={"query": "论文摘要需要写什么"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["citations"] == [{"title": "数学建模写作规范", "chunk_index": 0}]
    assert data["invalid_citations"] == ["[不存在的文档 #7]"]
    assert data["citations_valid"] is False


def test_answer_without_model_key_returns_503(
    client, make_user, login, auth_headers, monkeypatch
):
    async def fake(messages, *, api_key=None, base_url=None):
        raise LLMUnavailable("DeepSeek API is not configured")

    monkeypatch.setattr("hub.knowledge.complete_chat_detailed", fake)
    headers, _document = _setup(client, make_user, login, auth_headers)

    response = client.post(
        "/api/v1/knowledge/answer",
        headers=headers,
        json={"query": "论文摘要需要写什么"},
    )
    assert response.status_code == 503


def test_answer_without_hits_returns_422(client, make_user, login, auth_headers, monkeypatch):
    async def fake(messages, *, api_key=None, base_url=None):
        raise AssertionError("model must not be called when nothing is retrieved")

    monkeypatch.setattr("hub.knowledge.complete_chat_detailed", fake)
    headers, _document = _setup(client, make_user, login, auth_headers)

    response = client.post(
        "/api/v1/knowledge/answer",
        headers=headers,
        json={"query": "zzzzzz"},
    )
    assert response.status_code == 422
