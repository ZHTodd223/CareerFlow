"""Fetch one public Job Radar release asset using bounded parallel byte ranges.

Only used in the research temp directory because the single-stream download is
slow in this network. Each worker writes its own chunk; the main thread checks
each byte range, concatenates in order and verifies the official SHA-256 before
exposing the final file. The manifest remains the source of truth.
"""
import concurrent.futures
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import requests

root = Path(sys.argv[1])
asset_key = sys.argv[2]  # jobs | jd_stream | calendar
manifest = json.loads((root / "radar-manifest.json").read_text(encoding="utf-8"))
if asset_key == "jd_stream":
    name, info = "jd_text.rows.jsonl.xz", manifest["variants"]["text_stream"]
else:
    name = {"jobs": "jobs.db.gz", "calendar": "calendar.db.gz"}[asset_key]
    info = manifest["files"][name]
size, expected = info["size"], info["sha256"]
downloads = root / "radar-downloads"
chunks_dir = downloads / (name + ".chunks")
chunks_dir.mkdir(parents=True, exist_ok=True)
proxies = {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"}
base = "https://github.com/lijiaqi-AI-Product-Manager/job_radar/releases/download/data-latest/"
chunk = 4 * 1024 * 1024
ranges = [(i, start, min(start + chunk - 1, size - 1)) for i, start in enumerate(range(0, size, chunk))]
log = root / "radar-parallel-download.log"


def emit(text):
    line = f"{time.strftime('%H:%M:%S')} {text}"
    print(line, flush=True)
    with log.open("a", encoding="utf-8") as out:
        out.write(line + "\n")


def fetch(part):
    i, start, end = part
    target = chunks_dir / f"{i:05}.bin"
    wanted = end - start + 1
    if target.exists() and target.stat().st_size == wanted:
        return i
    for attempt in range(1, 6):
        try:
            response = requests.get(
                base + info["asset"],
                headers={"Range": f"bytes={start}-{end}", "User-Agent": "CareerFlow-research/0.1"},
                proxies=proxies, timeout=(15, 70),
            )
            response.raise_for_status()
            if response.status_code != 206 or len(response.content) != wanted or response.headers.get("Content-Range") != f"bytes {start}-{end}/{size}":
                raise ValueError(f"unexpected range response {response.status_code}, {len(response.content)}, {response.headers.get('Content-Range')}")
            target.write_bytes(response.content)
            return i
        except Exception as exc:
            emit(f"RETRY {name} chunk={i} attempt={attempt} {type(exc).__name__}: {str(exc)[:120]}")
            time.sleep(min(attempt * 2, 8))
    raise RuntimeError(f"chunk {i} failed after retries")


emit(f"BEGIN {name} size={size} chunks={len(ranges)} workers=4")
started = time.perf_counter()
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    futures = [pool.submit(fetch, part) for part in ranges]
    for future in concurrent.futures.as_completed(futures):
        i = future.result()
        emit(f"DONE_CHUNK {name} chunk={i} received={sum(1 for f in futures if f.done())}/{len(futures)} elapsed={time.perf_counter() - started:.1f}s")
partial = downloads / (name + ".assembled-part")
with partial.open("wb") as out:
    for i, _, _ in ranges:
        out.write((chunks_dir / f"{i:05}.bin").read_bytes())
with partial.open("rb") as handle:
    actual = hashlib.file_digest(handle, "sha256").hexdigest()
if partial.stat().st_size != size or actual != expected:
    raise SystemExit(f"INTEGRITY_FAILED {name} size={partial.stat().st_size} expected={size} sha={actual} expected_sha={expected}")
os.replace(partial, downloads / name)
emit(f"VERIFIED {name} size={size} sha256={actual} elapsed={time.perf_counter() - started:.1f}s")
