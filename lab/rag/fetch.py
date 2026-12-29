"""Multi-connection HTTP range downloader used by the RAG lab.

Usage:
    python lab/rag/fetch.py <url> <output_path> [--connections 8] [--retries 4]

Why: single-stream downloads on this network top out around 0.8-1.4 MB/s while
the torch cu128 wheel is ~2.9 GB. Parallel range requests reach ~7 MB/s and
finish in minutes. Falls back to a single stream when the server ignores Range.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

CHUNK = 16 * 1024 * 1024
USER_AGENT = "aop-rag-lab-fetch/1.0"


def _head_size(url: str) -> tuple[int, bool]:
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        length = int(response.headers.get("Content-Length") or 0)
        accept_ranges = (response.headers.get("Accept-Ranges") or "").lower() == "bytes"
        return length, accept_ranges


def _download_part(url: str, start: int, end: int, target: Path, retries: int) -> int:
    expected = end - start + 1
    for attempt in range(1, retries + 1):
        try:
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Range": f"bytes={start}-{end}",
                },
            )
            with urllib.request.urlopen(request, timeout=60) as response, target.open("wb") as handle:
                while True:
                    block = response.read(1024 * 256)
                    if not block:
                        break
                    handle.write(block)
            written = target.stat().st_size
            if written == expected:
                return written
            raise OSError(f"short read {written}/{expected}")
        except Exception as exc:  # noqa: BLE001 - retry any transport error
            if attempt >= retries:
                raise OSError(f"part {start}-{end} failed after {retries} tries: {exc}") from exc
            time.sleep(1.5 * attempt)
    raise AssertionError("unreachable")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("output")
    parser.add_argument("--connections", type=int, default=8)
    parser.add_argument("--retries", type=int, default=4)
    args = parser.parse_args()

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    total, accept_ranges = _head_size(args.url)
    if total <= 0:
        print("server did not report Content-Length; refusing", file=sys.stderr)
        return 2
    if output.exists() and output.stat().st_size == total:
        print(f"already complete: {output} ({total} bytes)")
        return 0
    if not accept_ranges:
        print("server does not support Range; falling back to single stream")
    if not accept_ranges or total <= CHUNK:
        request = urllib.request.Request(args.url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=120) as response, output.open("wb") as handle:
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                handle.write(block)
        print(f"done: {output} ({output.stat().st_size} bytes)")
        return 0

    parts_dir = output.with_suffix(output.suffix + ".parts")
    parts_dir.mkdir(exist_ok=True)
    jobs: list[tuple[int, int, int]] = []
    index = 0
    offset = 0
    while offset < total:
        end = min(total - 1, offset + CHUNK - 1)
        jobs.append((index, offset, end))
        index += 1
        offset = end + 1

    lock = threading.Lock()
    done_bytes = 0
    started = time.monotonic()

    def run(job: tuple[int, int, int]) -> int:
        number, start, end = job
        part = parts_dir / f"{number:05d}.part"
        if part.exists() and part.stat().st_size == end - start + 1:
            return end - start + 1
        return _download_part(args.url, start, end, part, args.retries)

    with ThreadPoolExecutor(max_workers=max(1, args.connections)) as pool:
        futures = {pool.submit(run, job): job for job in jobs}
        for future in as_completed(futures):
            size = future.result()
            with lock:
                done_bytes += size
                elapsed = max(0.001, time.monotonic() - started)
                print(
                    f"{done_bytes / 1048576:7.1f}/{total / 1048576:.1f} MB "
                    f"({done_bytes / elapsed / 1048576:5.1f} MB/s)",
                    flush=True,
                )

    temp = output.with_suffix(output.suffix + ".merging")
    with temp.open("wb") as handle:
        for job in jobs:
            part = parts_dir / f"{job[0]:05d}.part"
            with part.open("rb") as source:
                while True:
                    block = source.read(1024 * 1024)
                    if not block:
                        break
                    handle.write(block)
    os.replace(temp, output)
    for job in jobs:
        (parts_dir / f"{job[0]:05d}.part").unlink(missing_ok=True)
    parts_dir.rmdir()
    print(f"done: {output} ({output.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
