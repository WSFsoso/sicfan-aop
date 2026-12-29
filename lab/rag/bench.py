"""Benchmark keyword (BM25) vs hybrid (embedding) vs full (embedding + rerank).

Usage (from project root, with `AOP_RAG_LAB_ROOT` pointing at the lab data directory):
    python lab/rag/bench.py --parser pypdf
    python lab/rag/bench.py --parser docling

Reads questions from lab/rag/questions.json (or --questions), chunks from
<root>/data/parsed/*.<parser>.txt (same chunking as ingest.py), queries the
service backed by the same Qdrant collection, and writes
<root>/results/bench-<parser>.json.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from config import load_config  # noqa: E402
from pipeline import RagEngine, keyword_scores, split_chunks  # noqa: E402


def load_questions(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_chunks(parsed_dir: Path, parser: str, chunk_chars: int, overlap: int) -> list[dict]:
    chunks: list[dict] = []
    suffix = f".{parser}.txt"
    paths = sorted(parsed_dir.glob(f"*{suffix}"))
    if not paths:
        raise SystemExit(f"no parsed text in {parsed_dir}; run ingest.py --parser {parser} first")
    for path in paths:
        stem = path.name[: -len(suffix)]
        document_id = f"doc-{stem}"
        text = path.read_text(encoding="utf-8")
        for index, content in enumerate(split_chunks(text, chunk_chars, overlap)):
            chunks.append(
                {
                    "document_id": document_id,
                    "chunk_index": index,
                    "title": stem,
                    "content": content,
                }
            )
    return chunks


def is_relevant(result: dict, question: dict) -> bool:
    if result.get("document_id") != question["expected_document"]:
        return False
    content = (result.get("content") or "").lower()
    snippet = (result.get("snippet") or "").lower()
    haystack = content + "\n" + snippet
    return any(keyword.lower() in haystack for keyword in question["keywords"])


def evaluate(results: list[dict], question: dict) -> dict:
    rank = None
    for index, result in enumerate(results, start=1):
        if is_relevant(result, question):
            rank = index
            break
    return {
        "rank": rank,
        "hit1": rank == 1,
        "hit3": rank is not None and rank <= 3,
        "mrr": round(1.0 / rank, 4) if rank else 0.0,
    }


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((pct / 100) * (len(ordered) - 1))))
    return round(ordered[index], 1)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parser", choices=["pypdf", "docling"], default="pypdf")
    parser.add_argument("--owner", default="lab")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--recall-k", type=int, default=20)
    parser.add_argument("--rerank-candidates", type=int, default=12)
    parser.add_argument("--modes", default="keyword,hybrid")
    parser.add_argument("--questions", default=str(HERE / "questions.json"))
    parser.add_argument("--tag", default=None)
    parser.add_argument(
        "--reindex",
        action="store_true",
        help="embed + upsert all corpus chunks into the configured collection before evaluating",
    )
    args = parser.parse_args()

    config = load_config()
    questions = load_questions(Path(args.questions))
    chunks = load_chunks(config.parsed_dir, args.parser, config.chunk_chars, config.chunk_overlap)
    modes = [item.strip() for item in args.modes.split(",") if item.strip()]
    if "full" in modes and config.rerank_model is None:
        raise SystemExit("mode 'full' needs a rerank model; set AOP_RAG_RERANK_MODEL or use --modes hybrid")
    needs_engine = any(mode in {"hybrid", "full"} for mode in modes) or args.reindex
    engine = RagEngine(config) if needs_engine else None

    if engine is not None and args.reindex:
        # Group chunks per document and (re)embed with the configured model.
        by_doc: dict[str, list[tuple[int, str]]] = {}
        titles: dict[str, str] = {}
        for chunk in chunks:
            by_doc.setdefault(chunk["document_id"], []).append((chunk["chunk_index"], chunk["content"]))
            titles[chunk["document_id"]] = chunk["title"]
        started = time.perf_counter()
        for document_id, doc_chunks in by_doc.items():
            engine.index_document(args.owner, document_id, titles[document_id], doc_chunks, replace=True)
        print(
            json.dumps(
                {
                    "reindexed": len(chunks),
                    "documents": len(by_doc),
                    "collection": config.collection,
                    "embed_model": config.embed_model.name,
                    "seconds": round(time.perf_counter() - started, 2),
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    if engine is not None:
        # Warm up model loading / CUDA context so the first question is not penalised.
        if any(mode in {"hybrid", "full"} for mode in modes):
            engine.search(args.owner, "warmup query 预热查询", top_k=1, mode="hybrid", recall_k=5)
        if "full" in modes:
            engine.rerank("warmup", ["warmup document"])

    detail: dict[str, list[dict]] = {mode: [] for mode in modes}
    latencies: dict[str, list[float]] = {mode: [] for mode in modes}
    # Context-enriched BM25: title + previous chunk tail scored alongside the chunk.
    ctx_index_texts: list[str] | None = None
    if "keyword_ctx" in modes:
        ctx_index_texts = []
        previous: dict[str, str] = {}
        for chunk in chunks:
            prev_tail = previous.get(chunk["document_id"], "")
            ctx_index_texts.append(f"{chunk['title']}\n{prev_tail}\n{chunk['content']}")
            previous[chunk["document_id"]] = chunk["content"][-200:]
    for question in questions:
        for mode in modes:
            started = time.perf_counter()
            if mode == "keyword":
                results = keyword_scores(chunks, question["query"], args.top_k)
            elif mode == "keyword_ctx":
                results = keyword_scores(chunks, question["query"], args.top_k, ctx_index_texts)
            else:
                outcome = engine.search(
                    args.owner,
                    question["query"],
                    top_k=args.top_k,
                    mode=mode,
                    recall_k=args.recall_k,
                    rerank_candidates=args.rerank_candidates,
                )
                results = outcome.results
            elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
            latencies[mode].append(elapsed_ms)
            metrics = evaluate(results, question)
            detail[mode].append(
                {
                    "id": question["id"],
                    "query": question["query"],
                    "category": question["category"],
                    "expected_document": question["expected_document"],
                    "latency_ms": elapsed_ms,
                    **metrics,
                    "top": [
                        {
                            "rank": index,
                            "document_id": item["document_id"],
                            "chunk_index": item["chunk_index"],
                            "score": item["score"],
                            "dense_score": item.get("dense_score"),
                            "rank_dense": item.get("rank_dense"),
                            "preview": " ".join(item["content"].split())[:120],
                        }
                        for index, item in enumerate(results[:3], start=1)
                    ],
                }
            )

    summary: dict[str, dict] = {}
    for mode in modes:
        entries = detail[mode]
        total = len(entries)
        summary[mode] = {
            "questions": total,
            "hit@1": round(sum(1 for item in entries if item["hit1"]) / total, 4),
            "hit@3": round(sum(1 for item in entries if item["hit3"]) / total, 4),
            "mrr": round(sum(item["mrr"] for item in entries) / total, 4),
            "latency_mean_ms": round(statistics.mean(latencies[mode]), 1),
            "latency_p50_ms": percentile(latencies[mode], 50),
            "latency_p95_ms": percentile(latencies[mode], 95),
        }

    report: dict = {
        "parser": args.parser,
        "owner": args.owner,
        "collection": config.collection,
        "embed_model": config.embed_model.name,
        "rerank_model": config.rerank_model.name if config.rerank_model else None,
        "top_k": args.top_k,
        "recall_k": args.recall_k,
        "rerank_candidates": args.rerank_candidates,
        "corpus": {"documents": len(DOCUMENTS), "chunks": len(chunks)},
        "summary": summary,
        "detail": detail,
    }
    if engine is not None:
        info = engine.stats()
        try:
            import torch

            if torch.cuda.is_available():
                info["vram_peak_allocated_mb"] = round(
                    torch.cuda.max_memory_allocated() / 1048576, 1
                )
                info["vram_peak_reserved_mb"] = round(
                    torch.cuda.max_memory_reserved() / 1048576, 1
                )
        except Exception:  # noqa: BLE001
            pass
        report["stats"] = info

    out = config.results_dir / f"bench-{args.tag or args.parser}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"summary": summary, "stats": report.get("stats")}, ensure_ascii=False, indent=2))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
