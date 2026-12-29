"""Runtime configuration for the local full-stack RAG lab.

Everything large (models, Qdrant data, parsed text) lives under ``AOP_RAG_LAB_ROOT``
(default ``~/aop-rag-lab``) so the project tree stays small and the production
server (.runtime / SQLite / keys) is never touched.

Model / collection overrides (defaults = the adopted lightweight stack):
    AOP_RAG_EMBED_MODEL    model dir name under <root>/models (default embeddinggemma-300m)
    AOP_RAG_DTYPE          bf16 | float32 (default bf16; fp16 is numerically unstable on this model)
    AOP_RAG_EMBED_DIM      optional Matryoshka truncation (e.g. 512; default full 768 dims)
    AOP_RAG_RERANK_MODEL   reranker dir name; empty string (default) disables reranking
    AOP_RAG_COLLECTION     Qdrant collection; default aop_knowledge for the legacy Qwen3
                           baseline, ``aop_knowledge__<model>[_d<dim>][_<dtype>]`` otherwise

Legacy two-model baseline can still be reproduced with:
    AOP_RAG_EMBED_MODEL=Qwen3-Embedding-0.6B
    AOP_RAG_RERANK_MODEL=Qwen3-Reranker-0.6B
    AOP_RAG_DTYPE=float32
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_EMBED_MODEL = "embeddinggemma-300m"
DEFAULT_RERANK_MODEL = ""
DEFAULT_EMBED_DTYPE = "bf16"
LEGACY_EMBED_MODEL = "Qwen3-Embedding-0.6B"
BASELINE_COLLECTION = "aop_knowledge"


@dataclass(frozen=True)
class LabConfig:
    root: Path
    embed_model: Path
    rerank_model: Path | None
    qdrant_path: Path
    parsed_dir: Path
    results_dir: Path
    collection: str = BASELINE_COLLECTION
    device: str = "cuda"
    chunk_chars: int = 1200
    chunk_overlap: int = 120
    embed_dim: int | None = None
    embed_dtype: str = "float32"
    service_host: str = "127.0.0.1"
    service_port: int = 8790
    service_token: str = ""


def _resolve_model_dir(models: Path, value: str) -> Path:
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate
    return models / value


def _collection_for(embed_model: str) -> str:
    if embed_model == LEGACY_EMBED_MODEL:
        return BASELINE_COLLECTION
    slug = re.sub(r"[^a-z0-9]+", "_", embed_model.lower()).strip("_")
    return f"{BASELINE_COLLECTION}__{slug}"


def load_config(root: str | os.PathLike[str] | None = None) -> LabConfig:
    base = Path(root or os.environ.get("AOP_RAG_LAB_ROOT") or (Path.home() / "aop-rag-lab"))
    models = base / "models"
    embed_name = os.environ.get("AOP_RAG_EMBED_MODEL", DEFAULT_EMBED_MODEL).strip() or DEFAULT_EMBED_MODEL
    rerank_raw = os.environ.get("AOP_RAG_RERANK_MODEL", DEFAULT_RERANK_MODEL).strip()
    dim_raw = os.environ.get("AOP_RAG_EMBED_DIM", "").strip()
    embed_dim = int(dim_raw) if dim_raw else None
    embed_dtype = os.environ.get("AOP_RAG_DTYPE", DEFAULT_EMBED_DTYPE).strip() or DEFAULT_EMBED_DTYPE
    collection = os.environ.get("AOP_RAG_COLLECTION", "").strip() or _collection_for(embed_name)
    if not os.environ.get("AOP_RAG_COLLECTION", "").strip():
        if embed_dim:
            collection = f"{collection}_d{embed_dim}"
        if embed_dtype.lower() not in {"float32", "fp32"}:
            collection = f"{collection}_{embed_dtype.lower()}"
    return LabConfig(
        root=base,
        embed_model=_resolve_model_dir(models, embed_name),
        rerank_model=_resolve_model_dir(models, rerank_raw) if rerank_raw else None,
        qdrant_path=base / "data" / "qdrant",
        parsed_dir=base / "data" / "parsed",
        results_dir=base / "results",
        collection=collection,
        device=os.environ.get("AOP_RAG_DEVICE", "cuda"),
        embed_dim=embed_dim,
        embed_dtype=embed_dtype,
        service_host=os.environ.get("AOP_RAG_HOST", "127.0.0.1"),
        service_port=int(os.environ.get("AOP_RAG_PORT", "8790")),
        service_token=os.environ.get("AOP_RAG_TOKEN", ""),
    )
