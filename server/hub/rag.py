"""Optional delegation to the external RAG retrieval service (hybrid/full modes).

The community edition of AOP ships keyword BM25 retrieval and never needs a model
server. For richer retrieval an operator can point the hub at the RAG service
(``lab/rag/service.py`` for local full-stack experiments, or a dedicated host):

- ``HUB_KNOWLEDGE_RAG_MODE=keyword`` (default): built-in BM25 only, service ignored.
- ``hybrid``: the service embeds the query (lab default: EmbeddingGemma-300M bf16)
  and searches Qdrant, without a reranker stage.
- ``full``: same as hybrid plus a reranker when the service is configured with one
  (e.g. Qwen3-Reranker-0.6B); the default lab service has no reranker and treats
  ``full`` as ``hybrid``.

Ownership stays in the hub database: the service only returns
``(document_id, chunk_index, score)`` candidates, and the hub re-reads content
from its own tables after checking the owner. Uploads and deletes are mirrored to
the service on a best-effort basis; any service failure falls back to BM25 so
search never becomes unavailable.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from hub.config import Settings

logger = logging.getLogger(__name__)

RAG_MODES = {"keyword", "hybrid", "full"}


class RagServiceError(RuntimeError):
    """Raised when the external RAG service rejects or fails a request."""


def enabled(settings: Settings) -> bool:
    return settings.knowledge_rag_mode in {"hybrid", "full"} and bool(
        settings.knowledge_rag_url.strip()
    )


def _base_url(settings: Settings) -> str:
    return settings.knowledge_rag_url.rstrip("/")


def _headers(settings: Settings) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    token = settings.knowledge_rag_token
    if token is not None:
        headers["Authorization"] = f"Bearer {token.get_secret_value()}"
    return headers


def _post_json(
    url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float
) -> dict[str, Any]:
    """Single seam for outbound RAG calls so tests can stub the transport."""

    response = httpx.post(url, json=payload, headers=headers, timeout=timeout)
    response.raise_for_status()
    return response.json()


def _delete(url: str, headers: dict[str, str], timeout: float) -> None:
    response = httpx.delete(url, headers=headers, timeout=timeout)
    response.raise_for_status()


def index_document(
    settings: Settings,
    *,
    owner_id: str,
    document_id: str,
    title: str,
    chunks: list[tuple[int, str]],
) -> bool:
    """Mirror one uploaded document to the RAG service. Best-effort; never raises."""

    if not enabled(settings):
        return False
    payload = {
        "owner_id": owner_id,
        "document_id": document_id,
        "title": title,
        "chunks": [{"chunk_index": index, "content": content} for index, content in chunks],
    }
    try:
        _post_json(
            f"{_base_url(settings)}/index",
            payload,
            _headers(settings),
            settings.knowledge_rag_timeout_seconds,
        )
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("RAG index sync failed for document %s: %s", document_id, exc)
        return False
    return True


def delete_document(settings: Settings, *, owner_id: str, document_id: str) -> bool:
    """Mirror a delete to the RAG service. Best-effort; never raises."""

    if not enabled(settings):
        return False
    try:
        _delete(
            f"{_base_url(settings)}/index/{document_id}?owner_id={owner_id}",
            _headers(settings),
            settings.knowledge_rag_timeout_seconds,
        )
    except httpx.HTTPError as exc:
        logger.warning("RAG delete sync failed for document %s: %s", document_id, exc)
        return False
    return True


def search(
    settings: Settings,
    *,
    owner_id: str,
    query: str,
    document_id: str | None,
    top_k: int,
) -> list[dict[str, Any]]:
    """Ask the RAG service for candidate chunks, ordered best-first.

    Returns a list of ``{"document_id", "chunk_index", "score"}`` dicts.
    Raises :class:`RagServiceError` on any transport or payload problem.
    """

    payload = {
        "owner_id": owner_id,
        "query": query,
        "document_id": document_id,
        "top_k": top_k,
        "mode": settings.knowledge_rag_mode,
    }
    try:
        data = _post_json(
            f"{_base_url(settings)}/search",
            payload,
            _headers(settings),
            settings.knowledge_rag_timeout_seconds,
        )
    except (httpx.HTTPError, ValueError) as exc:
        raise RagServiceError(str(exc)) from exc
    raw = data.get("results") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        raise RagServiceError("RAG service returned no results list")
    candidates: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            candidates.append(
                {
                    "document_id": str(item["document_id"]),
                    "chunk_index": int(item["chunk_index"]),
                    "score": float(item["score"]),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    return candidates
