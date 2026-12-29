"""Lightweight knowledge base: text/DOCX/PDF upload, chunking, keyword BM25 search.

Scope (deliberately small, do not overstate):
- Supported: text/plain, text/markdown, application/json, text/csv, plain-text DOCX
  (paragraph text only, no tables/images) and text-layer PDF (pypdf, no OCR or
  layout analysis) via JSON API; fixed-window chunking; per-owner isolation;
  per-owner byte quota; keyword search using BM25 over character bigrams (CJK)
  and words.
- Optional retrieval upgrade: with HUB_KNOWLEDGE_RAG_MODE=hybrid|full and
  HUB_KNOWLEDGE_RAG_URL set, uploads are mirrored to the external RAG service
  (lab/rag; lab default EmbeddingGemma-300M bf16 + Qdrant, no reranker; the
  legacy Qwen3-Embedding + Qwen3-Reranker stack is still selectable via env)
  and search delegates to it, falling back to BM25 when the service is
  unavailable. See hub/rag.py.
- NOT implemented in the hub itself: Docling layout/table parsing, embedding
  models, rerankers, vector indexes, background ingestion.
- Answer-with-citations: POST /answer retrieves top chunks, asks the configured
  model provider (personal key > admin default > environment) to answer using
  only those chunks, then validates every ``[title #chunk]`` marker against the
  retrieved set. It is not a general chat endpoint and does not store answers.
"""

from __future__ import annotations

import base64
import binascii
import io
import logging
import math
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import PurePath

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from hub import rag
from hub.config import Settings, get_settings
from hub.database import get_db
from hub.dependencies import get_active_user
from hub.llm import LLMResponseError, LLMUnavailable, complete_chat_detailed
from hub.model_credentials import personal_key
from hub.model_defaults import effective as effective_model
from hub.models import KnowledgeChunk, KnowledgeDocument, User
from hub.schemas import (
    KnowledgeAnswerRequest,
    KnowledgeAnswerResponse,
    KnowledgeDocumentCreate,
    KnowledgeDocumentOut,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    KnowledgeUsageOut,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"])

ALLOWED_EXTENSIONS = {
    "",
    ".txt",
    ".text",
    ".md",
    ".markdown",
    ".json",
    ".csv",
    ".log",
    ".docx",
    ".pdf",
}
ALLOWED_MIME_TYPES = {
    "text/plain",
    "text/markdown",
    "text/x-markdown",
    "application/json",
    "text/csv",
    "text/x-log",
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
DEFAULT_MIME_BY_SUFFIX = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
BINARY_SUFFIXES = {".pdf", ".docx"}
BINARY_MIME_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
DOCX_NAMESPACE = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_DOCX_XML_BYTES = 50_000_000
MAX_PDF_PAGES = 200
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_WORD_RE = re.compile(r"[a-z0-9_]+")


class DocumentExtractionError(ValueError):
    pass


def extract_docx_text(raw: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML_BYTES:
                raise DocumentExtractionError("DOCX document.xml is too large")
            xml = archive.read(info)
    except DocumentExtractionError:
        raise
    except (zipfile.BadZipFile, KeyError, RuntimeError, OSError) as exc:
        raise DocumentExtractionError("Unable to read DOCX document") from exc
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise DocumentExtractionError("Invalid DOCX XML") from exc
    paragraphs: list[str] = []
    for paragraph in root.iter(DOCX_NAMESPACE + "p"):
        text = "".join(node.text or "" for node in paragraph.iter(DOCX_NAMESPACE + "t")).strip()
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


def extract_pdf_text(raw: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - declared dependency, defensive guard
        raise DocumentExtractionError("PDF extraction is unavailable on this server") from exc
    try:
        reader = PdfReader(io.BytesIO(raw))
    except Exception as exc:
        raise DocumentExtractionError("Unable to read PDF document") from exc
    if reader.is_encrypted:
        try:
            unlocked = reader.decrypt("")
        except Exception as exc:
            raise DocumentExtractionError("Encrypted PDF is not supported") from exc
        if not unlocked:
            raise DocumentExtractionError("Encrypted PDF is not supported")
    pages: list[str] = []
    for page in reader.pages[:MAX_PDF_PAGES]:
        try:
            pages.append(page.extract_text() or "")
        except Exception:
            continue
    return "\n".join(pages)


def split_chunks(text: str, chunk_chars: int, overlap: int) -> list[str]:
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


def query_terms(query: str) -> list[str]:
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


def _snippet(content: str, terms: list[str], width: int = 240) -> str:
    lowered = content.lower()
    positions = [lowered.find(term) for term in terms]
    positions = [position for position in positions if position >= 0]
    start = max(0, min(positions) - 40) if positions else 0
    piece = content[start : start + width]
    if start > 0:
        piece = "…" + piece
    if start + width < len(content):
        piece = piece + "…"
    return piece


def create_document(
    db: Session, settings: Settings, user: User, request: KnowledgeDocumentCreate
) -> KnowledgeDocument:
    filename = (request.filename or "").strip()
    suffix = PurePath(filename).suffix.lower() if filename else ""
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"Unsupported document type '{suffix}'; only text, DOCX and PDF are accepted",
        )
    mime_type = (request.mime_type or "").strip() or DEFAULT_MIME_BY_SUFFIX.get(suffix, "text/plain")
    if mime_type not in ALLOWED_MIME_TYPES:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"Unsupported mime type '{mime_type}'",
        )
    if request.content_base64:
        try:
            raw = base64.b64decode(request.content_base64.strip(), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid base64 content") from exc
    else:
        raw = request.content.encode("utf-8")
    if len(raw) > settings.knowledge_max_document_bytes:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, "Document exceeds the per-document size limit"
        )
    used = int(
        db.scalar(
            select(func.coalesce(func.sum(KnowledgeDocument.size_bytes), 0)).where(
                KnowledgeDocument.owner_id == user.id
            )
        )
        or 0
    )
    if used + len(raw) > settings.knowledge_max_bytes_per_user:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Knowledge base quota exceeded")
    binary = suffix in BINARY_SUFFIXES or mime_type in BINARY_MIME_TYPES
    if binary and not request.content_base64:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Binary documents must be provided as content_base64",
        )
    if binary:
        try:
            text = extract_pdf_text(raw) if suffix == ".pdf" or mime_type == "application/pdf" else extract_docx_text(raw)
        except DocumentExtractionError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Text documents must be UTF-8 encoded"
            ) from exc
    chunks = split_chunks(
        text,
        settings.knowledge_chunk_chars,
        settings.knowledge_chunk_overlap,
    )
    if not chunks:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Document contains no extractable text",
        )
    async_ingest = bool(settings.knowledge_async_ingest)
    document = KnowledgeDocument(
        owner_id=user.id,
        title=request.title.strip(),
        filename=filename,
        mime_type=mime_type,
        size_bytes=len(raw),
        chunk_count=0 if async_ingest else len(chunks),
        status="pending" if async_ingest else "ready",
        source_text=text if async_ingest else None,
    )
    db.add(document)
    db.flush()
    if not async_ingest:
        for index, content in enumerate(chunks):
            db.add(
                KnowledgeChunk(
                    document_id=document.id,
                    owner_id=user.id,
                    chunk_index=index,
                    content=content,
                )
            )
    db.commit()
    db.refresh(document)
    if not async_ingest:
        rag.index_document(
            settings,
            owner_id=user.id,
            document_id=document.id,
            title=document.title,
            chunks=list(enumerate(chunks)),
        )
    return document


def process_pending_documents(
    db: Session, settings: Settings, *, limit: int = 4
) -> int:
    """DB-backed ingestion queue: chunk pending documents and mirror them to RAG.

    Safe to call repeatedly: chunks are replaced for the document and status only
    moves pending -> ready/failed. Failures are recorded on the document row.
    """
    pending = list(
        db.scalars(
            select(KnowledgeDocument)
            .where(KnowledgeDocument.status == "pending")
            .order_by(KnowledgeDocument.created_at)
            .limit(max(1, limit))
        )
    )
    processed = 0
    for document in pending:
        document_id = document.id
        owner_id = document.owner_id
        title = document.title
        try:
            chunks = split_chunks(
                document.source_text or "",
                settings.knowledge_chunk_chars,
                settings.knowledge_chunk_overlap,
            )
            if not chunks:
                raise ValueError("Document contains no extractable text")
            db.query(KnowledgeChunk).filter(
                KnowledgeChunk.document_id == document_id
            ).delete(synchronize_session=False)
            for index, content in enumerate(chunks):
                db.add(
                    KnowledgeChunk(
                        document_id=document_id,
                        owner_id=owner_id,
                        chunk_index=index,
                        content=content,
                    )
                )
            document.chunk_count = len(chunks)
            document.status = "ready"
            document.error = None
            document.source_text = None
            db.commit()
        except Exception as exc:  # noqa: BLE001 - record failure on the document row
            db.rollback()
            failed = db.get(KnowledgeDocument, document_id)
            if failed is not None:
                failed.status = "failed"
                failed.error = f"{type(exc).__name__}: {exc}"[:500]
                db.commit()
            continue
        rag.index_document(
            settings,
            owner_id=owner_id,
            document_id=document_id,
            title=title,
            chunks=list(enumerate(chunks)),
        )
        processed += 1
    return processed


def search_chunks(
    db: Session,
    user: User,
    query: str,
    *,
    document_id: str | None = None,
    top_k: int = 8,
) -> list[dict]:
    terms = query_terms(query)
    if not terms:
        return []
    statement = (
        select(KnowledgeChunk, KnowledgeDocument.title)
        .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
        .where(
            KnowledgeChunk.owner_id == user.id,
            KnowledgeDocument.owner_id == user.id,
        )
    )
    if document_id:
        statement = statement.where(KnowledgeChunk.document_id == document_id)
    rows = list(db.execute(statement))
    if not rows:
        return []
    lowered = [(chunk, title, chunk.content.lower()) for chunk, title in rows]
    count = len(lowered)
    avg_len = sum(len(content) for _, _, content in lowered) / max(1, count)
    df = {term: sum(1 for _, _, content in lowered if term in content) for term in terms}
    k1, b = 1.5, 0.75
    scored: list[tuple[float, KnowledgeChunk, str]] = []
    for chunk, title, content in lowered:
        length = len(content)
        score = 0.0
        for term in terms:
            tf = content.count(term)
            if tf <= 0:
                continue
            idf = math.log(1 + (count - df[term] + 0.5) / (df[term] + 0.5))
            score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / max(1.0, avg_len)))
        if score > 0:
            scored.append((score, chunk, title))
    scored.sort(key=lambda item: (-item[0], item[1].document_id, item[1].chunk_index))
    results: list[dict] = []
    for score, chunk, title in scored[: max(1, int(top_k))]:
        results.append(
            {
                "document_id": chunk.document_id,
                "title": title,
                "chunk_index": chunk.chunk_index,
                "score": round(score, 4),
                "snippet": _snippet(chunk.content, terms),
            }
        )
    return results


def _owned_document(db: Session, user: User, document_id: str) -> KnowledgeDocument:
    document = db.get(KnowledgeDocument, document_id)
    if document is None or document.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return document


@router.get("/usage", response_model=KnowledgeUsageOut)
def knowledge_usage(
    user: User = Depends(get_active_user), db: Session = Depends(get_db)
) -> dict:
    settings = get_settings()
    documents = int(
        db.scalar(
            select(func.count())
            .select_from(KnowledgeDocument)
            .where(KnowledgeDocument.owner_id == user.id)
        )
        or 0
    )
    used = int(
        db.scalar(
            select(func.coalesce(func.sum(KnowledgeDocument.size_bytes), 0)).where(
                KnowledgeDocument.owner_id == user.id
            )
        )
        or 0
    )
    quota = int(settings.knowledge_max_bytes_per_user)
    return {
        "documents": documents,
        "bytes": used,
        "quota_bytes": quota,
        "remaining_bytes": max(0, quota - used),
    }


@router.get("/documents", response_model=list[KnowledgeDocumentOut])
def list_documents(
    user: User = Depends(get_active_user), db: Session = Depends(get_db)
) -> list[KnowledgeDocument]:
    return list(
        db.scalars(
            select(KnowledgeDocument)
            .where(KnowledgeDocument.owner_id == user.id)
            .order_by(KnowledgeDocument.created_at.desc())
        )
    )


@router.post(
    "/documents", response_model=KnowledgeDocumentOut, status_code=status.HTTP_201_CREATED
)
def upload_document(
    request: KnowledgeDocumentCreate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> KnowledgeDocument:
    return create_document(db, get_settings(), user, request)


@router.get("/documents/{document_id}", response_model=KnowledgeDocumentOut)
def get_document(
    document_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> KnowledgeDocument:
    return _owned_document(db, user, document_id)


@router.get("/documents/{document_id}/chunks/{chunk_index}")
def get_chunk(
    document_id: str,
    chunk_index: int,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> dict:
    _owned_document(db, user, document_id)
    chunk = db.scalar(
        select(KnowledgeChunk).where(
            KnowledgeChunk.document_id == document_id,
            KnowledgeChunk.owner_id == user.id,
            KnowledgeChunk.chunk_index == chunk_index,
        )
    )
    if chunk is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Chunk not found")
    return {
        "document_id": document_id,
        "chunk_index": chunk.chunk_index,
        "content": chunk.content,
    }


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> None:
    document = _owned_document(db, user, document_id)
    db.query(KnowledgeChunk).filter(
        KnowledgeChunk.document_id == document.id,
        KnowledgeChunk.owner_id == user.id,
    ).delete()
    db.delete(document)
    db.commit()
    rag.delete_document(get_settings(), owner_id=user.id, document_id=document_id)


def _merge_rag_results(
    db: Session,
    user: User,
    candidates: list[dict],
    query: str,
    document_id: str | None,
    top_k: int,
) -> list[dict]:
    """Resolve RAG service candidates against hub-owned chunks and score order."""

    wanted = {
        str(item["document_id"])
        for item in candidates
        if not document_id or str(item["document_id"]) == document_id
    }
    if not wanted:
        return []
    rows = db.execute(
        select(KnowledgeChunk, KnowledgeDocument.title)
        .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
        .where(
            KnowledgeChunk.owner_id == user.id,
            KnowledgeDocument.owner_id == user.id,
            KnowledgeChunk.document_id.in_(wanted),
        )
    )
    lookup = {
        (chunk.document_id, chunk.chunk_index): (chunk, title) for chunk, title in rows
    }
    terms = query_terms(query)
    results: list[dict] = []
    for candidate in candidates:
        key = (str(candidate["document_id"]), int(candidate["chunk_index"]))
        found = lookup.get(key)
        if found is None:
            continue
        chunk, title = found
        results.append(
            {
                "document_id": chunk.document_id,
                "title": title,
                "chunk_index": chunk.chunk_index,
                "score": round(float(candidate["score"]), 4),
                "snippet": _snippet(chunk.content, terms),
            }
        )
        if len(results) >= max(1, int(top_k)):
            break
    return results


@router.post("/search", response_model=KnowledgeSearchResponse)
def search(
    request: KnowledgeSearchRequest,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> dict:
    if request.document_id:
        _owned_document(db, user, request.document_id)
    results, retrieval_mode = _retrieve(
        db, user, request.query, request.document_id, request.top_k, get_settings()
    )
    return {"query": request.query, "results": results, "mode": retrieval_mode}


CITATION_RE = re.compile(r"\[([^\[\]#\n]{1,200}?)\s*#(\d+)\]")
ANSWER_SYSTEM_PROMPT = (
    "你是知识库问答助手。只能依据用户提供的资料回答，禁止使用资料之外的知识。"
    "回答中的每个事实性结论后都要用 [标题 #分块号] 的格式标注来源，标题与分块号必须与资料头部完全一致。"
    "如果资料不足以回答，请直接说明“资料中没有足够信息回答该问题”，不要编造。"
)


def _retrieve(
    db: Session,
    user: User,
    query: str,
    document_id: str | None,
    top_k: int,
    settings: Settings,
) -> tuple[list[dict], str]:
    results: list[dict] = []
    retrieval_mode = "keyword"
    if rag.enabled(settings):
        try:
            candidates = rag.search(
                settings,
                owner_id=user.id,
                query=query,
                document_id=document_id,
                top_k=top_k,
            )
            results = _merge_rag_results(
                db, user, candidates, query, document_id, top_k
            )
            if results:
                retrieval_mode = settings.knowledge_rag_mode
        except rag.RagServiceError as exc:
            logger.warning("RAG service search failed, falling back to keyword: %s", exc)
    if not results:
        results = search_chunks(
            db,
            user,
            query,
            document_id=document_id,
            top_k=top_k,
        )
    return results, retrieval_mode


@router.post("/answer", response_model=KnowledgeAnswerResponse)
async def answer_question(
    request: KnowledgeAnswerRequest,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> dict:
    if request.document_id:
        _owned_document(db, user, request.document_id)
    settings = get_settings()
    results, retrieval_mode = _retrieve(
        db, user, request.query, request.document_id, request.top_k, settings
    )
    if not results:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "No matching knowledge chunks; upload documents or adjust the query",
        )

    references: list[dict] = []
    blocks: list[str] = []
    for item in results[: request.top_k]:
        chunk = db.scalar(
            select(KnowledgeChunk).where(
                KnowledgeChunk.document_id == item["document_id"],
                KnowledgeChunk.owner_id == user.id,
                KnowledgeChunk.chunk_index == item["chunk_index"],
            )
        )
        if chunk is None:
            continue
        references.append(item)
        blocks.append(
            f"资料 {len(blocks) + 1}\n标题：{item['title']}\n分块号：#{item['chunk_index']}\n"
            f"内容：{chunk.content[:2000]}"
        )
    if not blocks:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "No readable knowledge chunks"
        )

    personal = personal_key(settings, user)
    model = effective_model(db, settings)
    api_key = personal or model.get("api_key") or ""
    base_url = "" if personal else model.get("base_url") or ""
    messages = [
        {"role": "system", "content": ANSWER_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"问题：{request.query}\n\n资料：\n" + "\n\n".join(blocks),
        },
    ]
    try:
        answer_text, usage = await complete_chat_detailed(
            messages, api_key=api_key or None, base_url=base_url or None
        )
    except LLMUnavailable as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Model provider is not configured; set a personal model key or ask the admin for a default model",
        ) from exc
    except LLMResponseError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Model provider request failed"
        ) from exc

    available = {(str(item["title"]), int(item["chunk_index"])) for item in references}
    citations: list[dict] = []
    invalid: list[str] = []
    seen: set[tuple[str, int]] = set()
    for match in CITATION_RE.finditer(answer_text):
        pair = (match.group(1).strip(), int(match.group(2)))
        if pair in seen:
            continue
        seen.add(pair)
        if pair in available:
            citations.append({"title": pair[0], "chunk_index": pair[1]})
        else:
            invalid.append(match.group(0))

    return {
        "query": request.query,
        "answer": answer_text,
        "citations": citations,
        "invalid_citations": invalid,
        "citations_valid": bool(citations) and not invalid,
        "references": references,
        "mode": retrieval_mode,
        "usage": usage,
    }
