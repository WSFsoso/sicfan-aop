from __future__ import annotations

from sqlalchemy import select

from hub.config import get_settings
from hub.database import SessionLocal
from hub.knowledge import create_document, process_pending_documents, search_chunks
from hub.models import KnowledgeChunk, KnowledgeDocument
from hub.schemas import KnowledgeDocumentCreate

CONTENT = "异步摄取队列测试：模型假设与灵敏度分析。" * 40


def test_async_ingest_pending_then_worker_ready(make_user):
    user = make_user(username="member", role="member")
    async_settings = get_settings().model_copy(
        update={
            "knowledge_async_ingest": True,
            "knowledge_chunk_chars": 100,
            "knowledge_chunk_overlap": 10,
        }
    )
    with SessionLocal() as db:
        document = create_document(
            db,
            async_settings,
            user,
            KnowledgeDocumentCreate(
                title="异步文档",
                filename="async.md",
                content=CONTENT,
                mime_type="text/markdown",
            ),
        )
        assert document.status == "pending"
        assert document.chunk_count == 0
        assert (
            db.scalars(
                select(KnowledgeChunk).where(KnowledgeChunk.document_id == document.id)
            ).all()
            == []
        )
        document_id = document.id

    with SessionLocal() as db:
        assert process_pending_documents(db, async_settings) == 1

    with SessionLocal() as db:
        document = db.get(KnowledgeDocument, document_id)
        assert document is not None
        assert document.status == "ready"
        assert document.chunk_count > 1
        assert document.error is None
        assert document.source_text is None
        chunks = db.scalars(
            select(KnowledgeChunk).where(KnowledgeChunk.document_id == document_id)
        ).all()
        assert len(chunks) == document.chunk_count
        hits = search_chunks(db, user, "异步摄取队列", top_k=3)
        assert hits and hits[0]["document_id"] == document_id
        assert process_pending_documents(db, async_settings) == 0


def test_worker_records_failure_on_unusable_text(make_user):
    user = make_user(username="member", role="member")
    with SessionLocal() as db:
        document = KnowledgeDocument(
            owner_id=user.id,
            title="空白文档",
            filename="blank.md",
            mime_type="text/plain",
            size_bytes=3,
            chunk_count=0,
            status="pending",
            source_text="   ",
        )
        db.add(document)
        db.commit()
        document_id = document.id

    settings = get_settings().model_copy(update={"knowledge_async_ingest": True})
    with SessionLocal() as db:
        assert process_pending_documents(db, settings) == 0
    with SessionLocal() as db:
        document = db.get(KnowledgeDocument, document_id)
        assert document is not None
        assert document.status == "failed"
        assert document.error
