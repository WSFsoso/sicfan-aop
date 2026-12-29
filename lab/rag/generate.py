"""Retrieve -> rerank -> generate a cited answer with DeepSeek (lab only).

Requires DEEPSEEK_API_KEY in the environment (never stored in the repo).
Usage (from project root):
    DEEPSEEK_API_KEY=sk-... python lab/rag/generate.py --question-id q08
    ... --question "自定义问题" --top-k 4 --mode full --out <root>/results/answer-q08.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from config import load_config  # noqa: E402
from pipeline import RagEngine  # noqa: E402

SYSTEM_PROMPT = (
    "你是数学建模竞赛论文辅助助手。只能依据用户提供的资料片段回答，"
    "引用资料时在句末标注对应编号，例如 [1][2]。若资料不足以回答，直接说明资料不足，不要编造。"
    "回答使用简体中文，简洁准确。"
)


def build_context(results: list[dict], max_chars: int = 6000) -> str:
    blocks: list[str] = []
    used = 0
    for index, item in enumerate(results, start=1):
        content = item["content"].strip()
        header = f"[{index}] 来源：{item.get('title') or item['document_id']} 片段#{item['chunk_index']}\n"
        budget = max_chars - used - len(header)
        if budget <= 100:
            break
        block = header + content[:budget]
        blocks.append(block)
        used += len(block)
    return "\n\n".join(blocks)


def generate(question: str, context: str, api_key: str, model: str, base_url: str) -> dict:
    payload = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"资料：\n{context}\n\n问题：{question}"},
        ],
    }
    started = time.perf_counter()
    response = httpx.post(
        f"{base_url.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json=payload,
        timeout=90.0,
    )
    response.raise_for_status()
    data = response.json()
    answer = data["choices"][0]["message"]["content"]
    return {
        "answer": answer,
        "usage": data.get("usage", {}),
        "model": data.get("model", model),
        "seconds": round(time.perf_counter() - started, 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--question", default=None)
    parser.add_argument("--question-id", default=None)
    parser.add_argument("--mode", choices=["hybrid", "full"], default="full")
    parser.add_argument("--owner", default="lab")
    parser.add_argument("--top-k", type=int, default=4)
    parser.add_argument("--model", default=os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"))
    parser.add_argument("--base-url", default=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"))
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        print("DEEPSEEK_API_KEY is not set; skipping generation", file=sys.stderr)
        return 2

    question = args.question
    if args.question_id:
        items = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
        matched = [item for item in items if item["id"] == args.question_id]
        if not matched:
            print(f"unknown question id: {args.question_id}", file=sys.stderr)
            return 2
        question = matched[0]["query"]
    if not question:
        print("--question or --question-id is required", file=sys.stderr)
        return 2

    config = load_config()
    engine = RagEngine(config)
    outcome = engine.search(args.owner, question, top_k=args.top_k, mode=args.mode)
    context = build_context(outcome.results)
    result = generate(question, context, api_key, args.model, args.base_url)

    cited = sorted({int(match) for match in re.findall(r"\[(\d+)\]", result["answer"])})
    report = {
        "question": question,
        "mode": args.mode,
        "sources": [
            {
                "citation": index,
                "document_id": item["document_id"],
                "chunk_index": item["chunk_index"],
                "title": item.get("title"),
                "score": item["score"],
                "dense_score": item.get("dense_score"),
            }
            for index, item in enumerate(outcome.results, start=1)
        ],
        "retrieval_timings": outcome.timings,
        "answer": result["answer"],
        "citations": cited,
        "citations_valid": bool(cited) and all(1 <= number <= len(outcome.results) for number in cited),
        "usage": result["usage"],
        "model": result["model"],
        "generation_seconds": result["seconds"],
        "total_ms": round(sum(outcome.timings.values()) + result["seconds"] * 1000, 1),
    }
    out = Path(args.out) if args.out else config.results_dir / "answer-latest.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
