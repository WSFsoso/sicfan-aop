"""Parse -> chunk -> embed -> Qdrant for the lab corpus.

Usage (from project root, with `AOP_RAG_LAB_ROOT` pointing at the lab data directory):
    python lab/rag/ingest.py --parser pypdf
    python lab/rag/ingest.py --parser docling
    ... --docs <root>/data/corpus --owner lab --skip-existing

Outputs:
    <root>/data/parsed/<stem>.<parser>.txt      cached parsed text
    <root>/data/qdrant/                         Qdrant local storage
    <root>/results/ingest-<parser>.json         timings + chunk counts
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from config import load_config  # noqa: E402
from pipeline import RagEngine, parse_pdf, split_chunks  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parser", choices=["pypdf", "docling"], default="pypdf")
    parser.add_argument("--docs", default=None)
    parser.add_argument("--owner", default="lab")
    parser.add_argument("--skip-existing", action="store_true")
    parser.add_argument("--no-index", action="store_true", help="parse+chunk only")
    args = parser.parse_args()

    config = load_config()
    docs_dir = Path(args.docs) if args.docs else config.root / "data" / "corpus"
    config.parsed_dir.mkdir(parents=True, exist_ok=True)
    config.results_dir.mkdir(parents=True, exist_ok=True)

    engine = None if args.no_index else RagEngine(config)
    report: dict = {
        "parser": args.parser,
        "owner": args.owner,
        "device": config.device,
        "chunk_chars": config.chunk_chars,
        "chunk_overlap": config.chunk_overlap,
        "documents": [],
    }
    total_chunks = 0
    loop_started = time.perf_counter()
    for pdf in sorted(docs_dir.glob("*.pdf")):
        document_id = f"doc-{pdf.stem}"
        cached = config.parsed_dir / f"{pdf.stem}.{args.parser}.txt"
        started = time.perf_counter()
        if args.skip_existing and cached.exists():
            text = cached.read_text(encoding="utf-8")
            parse_seconds = 0.0
            pages = None
            cached_hit = True
        else:
            parsed = parse_pdf(pdf, args.parser)
            text = parsed["text"]
            pages = parsed["pages"]
            parse_seconds = parsed["seconds"]
            cached.write_text(text, encoding="utf-8")
            cached_hit = False
        chunks = split_chunks(text, config.chunk_chars, config.chunk_overlap)
        entry = {
            "document_id": document_id,
            "file": pdf.name,
            "bytes": pdf.stat().st_size,
            "pages": pages,
            "chars": len(text),
            "chunks": len(chunks),
            "parse_seconds": round(parse_seconds, 3),
            "parse_cached": cached_hit,
        }
        if engine is not None:
            info = engine.index_document(
                args.owner, document_id, pdf.stem, list(enumerate(chunks)), replace=True
            )
            entry.update(
                {
                    "embed_seconds": info.get("embed_seconds", 0.0),
                    "upsert_seconds": info.get("upsert_seconds", 0.0),
                    "index_seconds": info.get("seconds", 0.0),
                }
            )
        total_chunks += len(chunks)
        report["documents"].append(entry)
        print(json.dumps(entry, ensure_ascii=False), flush=True)

    report["total_chunks"] = total_chunks
    report["total_seconds"] = round(time.perf_counter() - loop_started, 3)
    if engine is not None:
        report["stats"] = engine.stats()
    out = config.results_dir / f"ingest-{args.parser}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
