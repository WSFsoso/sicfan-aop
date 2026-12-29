"""Local full-stack RAG engine: parse -> chunk -> embed -> Qdrant -> rerank.

Runs on the Windows dev host (RTX 5070 Ti Laptop, 12 GB VRAM) as a stand-in for a
dedicated retrieval server. The hub talks to it through ``service.py``; the CLI
scripts (ingest/bench) reuse the same engine for offline experiments.
"""

from __future__ import annotations

import math
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from config import LabConfig

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_WORD_RE = re.compile(r"[a-z0-9_]+")
POINT_NAMESPACE = uuid.UUID("6f1d2c9a-6a0e-4c3e-9f39-2f1a5b7c8d10")


def query_terms(query: str) -> list[str]:
    """Same tokenisation as hub/knowledge.py (words + CJK bigrams)."""

    terms: list[str] = []
    for token in _WORD_RE.findall(query.lower()):
        if len(token) >= 2:
            terms.append(token)
    for run in _CJK_RE.findall(query):
        if len(run) == 1:
            terms.append(run)
        else:
            terms.extend(run[i : i + 2] for i in range(len(run) - 1))
    return list(dict.fromkeys(terms))[:32]


def split_chunks(text: str, chunk_chars: int = 1200, overlap: int = 120) -> list[str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []
    size = max(100, int(chunk_chars))
    step_overlap = max(0, min(int(overlap), size - 1))
    if len(normalized) <= size:
        return [normalized]
    chunks: list[str] = []
    start = 0
    length = len(normalized)
    while start < length:
        end = min(length, start + size)
        piece = normalized[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= length:
            break
        start = end - step_overlap
    return chunks


def parse_pdf(path: Path, parser: str = "pypdf") -> dict[str, Any]:
    """Extract text from a PDF. ``pypdf`` = plain text layer, ``docling`` = layout/markdown."""

    if parser == "pypdf":
        from pypdf import PdfReader

        started = time.perf_counter()
        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "") for page in reader.pages]
        text = "\n".join(pages)
        return {
            "parser": "pypdf",
            "text": text,
            "pages": len(pages),
            "seconds": time.perf_counter() - started,
        }
    if parser == "docling":
        import os

        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        # Digital PDFs have a text layer; skip OCR by default to avoid OCR model
        # downloads and CPU cost. Table structure model stays on by default.
        enable_ocr = os.environ.get("AOP_DOCLING_OCR", "0") == "1"
        enable_tables = os.environ.get("AOP_DOCLING_TABLES", "1") == "1"
        options = PdfPipelineOptions()
        options.do_ocr = enable_ocr
        options.do_table_structure = enable_tables

        started = time.perf_counter()
        converter = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
        )
        result = converter.convert(str(path))
        document = result.document
        text = document.export_to_markdown()
        pages = len(getattr(document, "pages", {}) or {})
        return {
            "parser": "docling",
            "text": text,
            "pages": pages,
            "seconds": time.perf_counter() - started,
            "do_ocr": enable_ocr,
            "do_table_structure": enable_tables,
        }
    raise ValueError(f"unknown parser: {parser}")


def keyword_scores(
    chunks: list[dict[str, Any]],
    query: str,
    top_k: int = 8,
    index_texts: list[str] | None = None,
) -> list[dict[str, Any]]:
    """BM25 baseline identical to hub.knowledge.search_chunks (for comparison).

    ``index_texts`` optionally supplies context-enriched text used only for
    scoring (e.g. title + neighbour prefix); returned ``content`` stays original.
    """

    terms = query_terms(query)
    if not terms or not chunks:
        return []
    lowered = [text.lower() for text in index_texts] if index_texts is not None else [chunk["content"].lower() for chunk in chunks]
    count = len(lowered)
    avg_len = sum(len(content) for content in lowered) / max(1, count)
    df = {term: sum(1 for content in lowered if term in content) for term in terms}
    k1, b = 1.5, 0.75
    scored: list[tuple[float, int]] = []
    for index, content in enumerate(lowered):
        length = len(content)
        score = 0.0
        for term in terms:
            tf = content.count(term)
            if tf <= 0:
                continue
            idf = math.log(1 + (count - df[term] + 0.5) / (df[term] + 0.5))
            score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / max(1.0, avg_len)))
        if score > 0:
            scored.append((score, index))
    scored.sort(key=lambda item: (-item[0], item[1]))
    results = []
    for score, index in scored[: max(1, int(top_k))]:
        chunk = chunks[index]
        results.append(
            {
                "document_id": chunk["document_id"],
                "chunk_index": chunk["chunk_index"],
                "title": chunk.get("title", ""),
                "content": chunk["content"],
                "score": round(score, 4),
                "dense_score": None,
                "rank_dense": None,
            }
        )
    return results


@dataclass
class RetrievalResult:
    results: list[dict[str, Any]] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)


class _StaticEmbedder:
    """Adapter so Model2Vec ``StaticModel`` looks like a SentenceTransformer."""

    def __init__(self, model: Any) -> None:
        self.model = model
        self.prompts: dict[str, str] = {}
        self.max_seq_length = getattr(model, "max_token_length", 512) or 512

    def encode(
        self,
        sentences: Any,
        *,
        prompt_name: str | None = None,
        normalize_embeddings: bool = True,
        batch_size: int = 32,
        convert_to_numpy: bool = True,
        show_progress_bar: bool = False,
        **_: Any,
    ) -> np.ndarray:
        texts = [sentences] if isinstance(sentences, str) else list(sentences)
        vectors = np.asarray(self.model.encode(texts), dtype=np.float32)
        if vectors.ndim == 1:
            vectors = vectors.reshape(1, -1)
        if normalize_embeddings:
            norms = np.linalg.norm(vectors, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            vectors = vectors / norms
        return vectors

    def get_sentence_embedding_dimension(self) -> int:
        for attr in ("dim", "embedding_dim", "dimension", "hidden_size"):
            value = getattr(self.model, attr, None)
            if isinstance(value, int) and value > 0:
                return value
        probe = np.asarray(self.model.encode(["probe"]), dtype=np.float32)
        return int(probe.shape[-1])


class RagEngine:
    """Lazy-loading wrapper around the embedding model, reranker and Qdrant."""

    def __init__(self, config: LabConfig) -> None:
        self.config = config
        self._embedder: Any = None
        self._reranker: Any = None
        self._client: Any = None
        self._dimension: int | None = None

    # ---- model loading -------------------------------------------------
    def _resolve_device(self) -> str:
        import torch

        if self.config.device.startswith("cuda") and not torch.cuda.is_available():
            return "cpu"
        return self.config.device

    @property
    def device(self) -> str:
        return self._resolve_device()

    @property
    def embedder(self) -> Any:
        if self._embedder is None:
            config_json = self.config.embed_model / "config.json"
            architectures: list[str] = []
            if config_json.exists():
                import json

                try:
                    architectures = list(json.loads(config_json.read_text(encoding="utf-8")).get("architectures") or [])
                except Exception:  # noqa: BLE001
                    architectures = []
            if "StaticModel" in architectures:
                from model2vec import StaticModel

                self._embedder = _StaticEmbedder(StaticModel.from_pretrained(str(self.config.embed_model)))
            else:
                from sentence_transformers import SentenceTransformer

                load_kwargs: dict[str, Any] = {
                    "device": self.device,
                    "trust_remote_code": True,
                }
                if self.config.embed_dim:
                    load_kwargs["truncate_dim"] = int(self.config.embed_dim)
                dtype_name = self.config.embed_dtype.lower()
                if dtype_name in {"float16", "fp16", "half"}:
                    import torch

                    load_kwargs["model_kwargs"] = {"torch_dtype": torch.float16}
                elif dtype_name in {"bfloat16", "bf16"}:
                    import torch

                    load_kwargs["model_kwargs"] = {"torch_dtype": torch.bfloat16}

                self._embedder = SentenceTransformer(str(self.config.embed_model), **load_kwargs)
            current = getattr(self._embedder, "max_seq_length", None)
            if not isinstance(current, int) or current <= 0 or current > 2048:
                self._embedder.max_seq_length = 2048
            self._dimension = self.embedding_dimension
        return self._embedder

    def _prompt_kwargs(self, kind: str) -> dict[str, str]:
        prompts = getattr(self.embedder, "prompts", None) or {}
        if prompts.get(kind):
            return {"prompt_name": kind}
        return {}

    def _text_prefix(self, kind: str) -> str:
        """E5 family expects literal ``query: `` / ``passage: `` prefixes."""

        if "e5" in self.config.embed_model.name.lower():
            return "query: " if kind == "query" else "passage: "
        return ""

    @property
    def embedding_dimension(self) -> int:
        if self.config.embed_dim:
            return int(self.config.embed_dim)
        getter = getattr(self.embedder, "get_embedding_dimension", None)
        if getter is None:
            getter = self.embedder.get_sentence_embedding_dimension
        return int(getter())

    @property
    def reranker(self) -> Any:
        if self.config.rerank_model is None:
            raise RuntimeError("rerank model disabled (AOP_RAG_RERANK_MODEL is empty)")
        if self._reranker is None:
            from sentence_transformers import CrossEncoder

            self._reranker = CrossEncoder(
                str(self.config.rerank_model),
                device=self.device,
                trust_remote_code=True,
                max_length=2048,
            )
        return self._reranker

    @property
    def client(self) -> Any:
        if self._client is None:
            from qdrant_client import QdrantClient

            self.config.qdrant_path.mkdir(parents=True, exist_ok=True)
            self._client = QdrantClient(path=str(self.config.qdrant_path))
            self._ensure_collection()
        return self._client

    def _ensure_collection(self) -> None:
        from qdrant_client.models import Distance, VectorParams

        with_dim = self.embedding_dimension
        self._dimension = with_dim
        collections = {item.name for item in self._client.get_collections().collections}
        if self.config.collection in collections:
            return
        self._client.create_collection(
            collection_name=self.config.collection,
            vectors_config=VectorParams(size=with_dim, distance=Distance.COSINE),
        )

    # ---- indexing ------------------------------------------------------
    def _point_id(self, owner_id: str, document_id: str, chunk_index: int) -> str:
        return str(uuid.uuid5(POINT_NAMESPACE, f"{owner_id}:{document_id}:{chunk_index}"))

    def encode_documents(self, texts: list[str], batch_size: int = 8) -> np.ndarray:
        prefix = self._text_prefix("document")
        if prefix:
            texts = [prefix + text for text in texts]
        vectors = self.embedder.encode(
            texts,
            batch_size=batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
            **self._prompt_kwargs("document"),
        )
        return np.asarray(vectors, dtype=np.float32)

    def encode_query(self, query: str) -> np.ndarray:
        prefix = self._text_prefix("query")
        vector = self.embedder.encode(
            [prefix + query],
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
            **self._prompt_kwargs("query"),
        )
        return np.asarray(vector[0], dtype=np.float32)

    def index_document(
        self,
        owner_id: str,
        document_id: str,
        title: str,
        chunks: list[tuple[int, str]],
        replace: bool = True,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        if not chunks:
            return {"chunks": 0, "seconds": 0.0}
        texts = [content for _, content in chunks]
        vectors = self.encode_documents(texts)
        embedded = time.perf_counter()
        if replace:
            self.delete_document(owner_id, document_id)
        from qdrant_client.models import PointStruct

        points = [
            PointStruct(
                id=self._point_id(owner_id, document_id, chunk_index),
                vector=vectors[row].tolist(),
                payload={
                    "owner_id": owner_id,
                    "document_id": document_id,
                    "title": title,
                    "chunk_index": chunk_index,
                    "content": content,
                },
            )
            for row, (chunk_index, content) in enumerate(chunks)
        ]
        batch = 64
        for offset in range(0, len(points), batch):
            self.client.upsert(collection_name=self.config.collection, points=points[offset : offset + batch])
        return {
            "chunks": len(chunks),
            "embed_seconds": round(embedded - started, 3),
            "upsert_seconds": round(time.perf_counter() - embedded, 3),
            "seconds": round(time.perf_counter() - started, 3),
        }

    def delete_document(self, owner_id: str, document_id: str) -> None:
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        self.client.delete(
            collection_name=self.config.collection,
            points_selector=Filter(
                must=[
                    FieldCondition(key="owner_id", match=MatchValue(value=owner_id)),
                    FieldCondition(key="document_id", match=MatchValue(value=document_id)),
                ]
            ),
            wait=True,
        )

    # ---- retrieval -----------------------------------------------------
    def _owner_filter(self, owner_id: str, document_id: str | None) -> Any:
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        conditions = [FieldCondition(key="owner_id", match=MatchValue(value=owner_id))]
        if document_id:
            conditions.append(FieldCondition(key="document_id", match=MatchValue(value=document_id)))
        return Filter(must=conditions)

    def rerank(self, query: str, docs: list[str], batch_size: int = 8) -> list[float]:
        """Qwen3-Reranker relevance probability in [0, 1] for each (query, doc) pair."""

        if not docs:
            return []
        raw = self.reranker.predict(
            [(query, doc) for doc in docs],
            batch_size=batch_size,
            show_progress_bar=False,
        )
        values = np.asarray(raw, dtype=np.float64).reshape(-1)
        probabilities = 1.0 / (1.0 + np.exp(-values))
        return [float(value) for value in probabilities]

    def search(
        self,
        owner_id: str,
        query: str,
        *,
        document_id: str | None = None,
        top_k: int = 8,
        mode: str = "full",
        recall_k: int = 20,
        rerank_candidates: int = 12,
    ) -> RetrievalResult:
        timings: dict[str, float] = {}
        started = time.perf_counter()
        vector = self.encode_query(query)
        timings["embed_query_ms"] = round((time.perf_counter() - started) * 1000, 1)

        recall_started = time.perf_counter()
        query_filter = self._owner_filter(owner_id, document_id)
        limit = max(recall_k, rerank_candidates, top_k)
        response = self.client.query_points(
            collection_name=self.config.collection,
            query=vector.tolist(),
            query_filter=query_filter,
            limit=limit,
            with_payload=True,
        )
        points = list(response.points)
        timings["qdrant_ms"] = round((time.perf_counter() - recall_started) * 1000, 1)

        candidates: list[dict[str, Any]] = []
        for rank, point in enumerate(points, start=1):
            payload = point.payload or {}
            candidates.append(
                {
                    "document_id": payload.get("document_id", ""),
                    "chunk_index": int(payload.get("chunk_index", 0)),
                    "title": payload.get("title", ""),
                    "content": payload.get("content", ""),
                    "dense_score": round(float(point.score), 4),
                    "rank_dense": rank,
                    "score": round(float(point.score), 4),
                }
            )

        if mode == "full" and self.config.rerank_model is not None and candidates:
            rerank_started = time.perf_counter()
            head = candidates[:rerank_candidates]
            scores = self.rerank(query, [item["content"] for item in head])
            for item, score in zip(head, scores):
                item["score"] = round(score, 4)
            head.sort(key=lambda item: (-item["score"], item["rank_dense"]))
            candidates = head + candidates[rerank_candidates:]
            timings["rerank_ms"] = round((time.perf_counter() - rerank_started) * 1000, 1)
        else:
            timings["rerank_ms"] = 0.0

        timings["total_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return RetrievalResult(results=candidates[: max(1, int(top_k))], timings=timings)

    # ---- introspection -------------------------------------------------
    def stats(self) -> dict[str, Any]:
        import torch

        info: dict[str, Any] = {
            "device": self.device,
            "collection": self.config.collection,
            "points": int(self.client.count(self.config.collection).count),
            "embed_model": self.config.embed_model.name,
            "embed_dim": self.embedding_dimension,
            "embed_dtype": self.config.embed_dtype,
            "rerank_model": self.config.rerank_model.name if self.config.rerank_model else None,
            "embed_loaded": self._embedder is not None,
            "rerank_loaded": self._reranker is not None,
        }
        if torch.cuda.is_available():
            free, total = torch.cuda.mem_get_info()
            info.update(
                {
                    "gpu": torch.cuda.get_device_name(0),
                    "vram_total_mb": round(total / 1048576, 1),
                    "vram_free_mb": round(free / 1048576, 1),
                    "vram_allocated_mb": round(torch.cuda.memory_allocated() / 1048576, 1),
                    "vram_reserved_mb": round(torch.cuda.memory_reserved() / 1048576, 1),
                }
            )
        return info
