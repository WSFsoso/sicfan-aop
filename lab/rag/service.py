"""HTTP service exposing the local RAG engine to the AOP hub.

Run:
    python lab/rag/service.py
or:
    uvicorn service:app --app-dir lab/rag --host 127.0.0.1 --port 8790

Default engine: EmbeddingGemma-300M (bf16) + Qdrant, hybrid retrieval, no reranker.
Set AOP_RAG_RERANK_MODEL (e.g. Qwen3-Reranker-0.6B) to enable the ``full`` stage.

Endpoints (all JSON):
    GET    /health
    POST   /index                      {owner_id, document_id, title, chunks:[{chunk_index, content}]}
    DELETE /index/{document_id}?owner_id=...
    POST   /search                     {owner_id, query, document_id?, top_k?, mode: "hybrid"|"full"}
                                       ("full" degrades to "hybrid" when no reranker is configured)

The hub keeps chunk content in SQLite; this service returns only
(document_id, chunk_index, score) on search so the hub can re-check ownership
before showing anything.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Any

# Allow `python lab/rag/service.py` and `uvicorn service:app --app-dir lab/rag`.
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from fastapi import Depends, FastAPI, Header, HTTPException, status  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from config import LabConfig, load_config  # noqa: E402
from pipeline import RagEngine  # noqa: E402

config: LabConfig = load_config()
engine = RagEngine(config)
_lock = threading.Lock()


class ChunkIn(BaseModel):
    chunk_index: int = Field(ge=0)
    content: str = Field(min_length=1, max_length=50_000)


class IndexRequest(BaseModel):
    owner_id: str = Field(min_length=1, max_length=100)
    document_id: str = Field(min_length=1, max_length=100)
    title: str = Field(default="", max_length=300)
    chunks: list[ChunkIn] = Field(min_length=1, max_length=5000)


class SearchRequest(BaseModel):
    owner_id: str = Field(min_length=1, max_length=100)
    query: str = Field(min_length=1, max_length=4000)
    document_id: str | None = None
    top_k: int = Field(default=8, ge=1, le=50)
    mode: str = "full"


def require_token(authorization: str | None = Header(default=None)) -> None:
    expected = config.service_token
    if not expected:
        return
    if authorization != f"Bearer {expected}":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token")


app = FastAPI(title="AOP RAG Lab", version="0.1.0")


@app.get("/health", dependencies=[Depends(require_token)])
def health() -> dict[str, Any]:
    modes = ["hybrid", "full"] if config.rerank_model is not None else ["hybrid"]
    # Serialise with other endpoints: stats() triggers lazy model/Qdrant loading,
    # and concurrent cold-start probes would otherwise load the model twice and
    # race on Qdrant's single-process local lock.
    with _lock:
        info = engine.stats()
    return {"status": "ok", "modes": modes, **info}


@app.post("/index", dependencies=[Depends(require_token)])
def index(request: IndexRequest) -> dict[str, Any]:
    chunks = [(item.chunk_index, item.content) for item in request.chunks]
    with _lock:
        info = engine.index_document(
            request.owner_id, request.document_id, request.title, chunks, replace=True
        )
    return {"ok": True, **info}


@app.delete("/index/{document_id}", dependencies=[Depends(require_token)])
def delete_document(document_id: str, owner_id: str) -> dict[str, Any]:
    with _lock:
        engine.delete_document(owner_id, document_id)
    return {"ok": True}


@app.post("/search", dependencies=[Depends(require_token)])
def search(request: SearchRequest) -> dict[str, Any]:
    mode = request.mode.strip().lower()
    if mode not in {"hybrid", "full"}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "mode must be hybrid or full")
    effective_mode = "full" if mode == "full" and config.rerank_model is not None else "hybrid"
    with _lock:
        outcome = engine.search(
            request.owner_id,
            request.query,
            document_id=request.document_id,
            top_k=request.top_k,
            mode=effective_mode,
        )
    return {
        "mode": effective_mode,
        "results": [
            {
                "document_id": item["document_id"],
                "chunk_index": item["chunk_index"],
                "title": item["title"],
                "score": item["score"],
                "dense_score": item["dense_score"],
                "rank_dense": item["rank_dense"],
            }
            for item in outcome.results
        ],
        "timings": outcome.timings,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=config.service_host, port=config.service_port, log_level="info")
