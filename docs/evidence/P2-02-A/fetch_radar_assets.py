"""Download official Job Radar release assets in verified ranges, one writer per file.

This is only a network workaround for the research environment. It does not
modify Job Radar or bypass access controls: assets are public, and every byte
count and SHA-256 is compared with the committed snapshot manifest.
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import requests

root = Path(sys.argv[1])
manifest = json.loads((root / "radar-manifest.json").read_text(encoding="utf-8"))
assets = {
    "jobs.db.gz": manifest["files"]["jobs.db.gz"],
    "jd_text.rows.jsonl.xz": manifest["variants"]["text_stream"],
    "calendar.db.gz": manifest["files"]["calendar.db.gz"],
}
downloads = root / "radar-downloads"
downloads.mkdir(exist_ok=True)
proxies = {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"}
base = "https://github.com/lijiaqi-AI-Product-Manager/job_radar/releases/download/data-latest/"
log = root / "radar-ranged-download.log"


def emit(message):
    line = f"{time.strftime('%H:%M:%S')} {message}"
    print(line, flush=True)
    with log.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


for name, info in assets.items():
    target = downloads / name
    size = info["size"]
    expected = info["sha256"]
    if target.exists() and target.stat().st_size == size and digest(target) == expected:
        emit(f"ALREADY_VERIFIED {name} {size}")
        continue
    partial = downloads / (name + ".research-part")
    started = time.perf_counter()
    chunk = 1024 * 1024 if name.endswith(".xz") else 2 * 1024 * 1024
    emit(f"BEGIN {name} expected_size={size} chunk={chunk}")
    with partial.open("wb") as out:
        for start in range(0, size, chunk):
            end = min(start + chunk - 1, size - 1)
            ok = False
            for attempt in range(1, 5):
                try:
                    response = requests.get(
                        base + info["asset"],
                        headers={"Range": f"bytes={start}-{end}", "User-Agent": "CareerFlow-research/0.1"},
                        proxies=proxies,
                        timeout=(12, 45),
                    )
                    response.raise_for_status()
                    got = len(response.content)
                    expected_range = f"bytes {start}-{end}/{size}"
                    if response.status_code != 206 or got != end - start + 1 or response.headers.get("Content-Range") != expected_range:
                        raise ValueError(f"bad range response {response.status_code}, {got} bytes, {response.headers.get('Content-Range')}")
                    out.write(response.content)
                    ok = True
                    break
                except Exception as exc:
                    emit(f"RETRY {name} offset={start} attempt={attempt} {type(exc).__name__}: {str(exc)[:120]}")
                    time.sleep(min(2 * attempt, 6))
            if not ok:
                raise SystemExit(f"download failed for {name} at offset {start}; partial kept at {partial}")
            written = start + chunk
            if (start // chunk) % 8 == 0 or written >= size:
                emit(f"PROGRESS {name} {min(written, size)}/{size} elapsed={time.perf_counter() - started:.1f}s")
    actual = digest(partial)
    if partial.stat().st_size != size or actual != expected:
        raise SystemExit(f"integrity check failed for {name}: actual={actual}, expected={expected}")
    os.replace(partial, target)
    emit(f"VERIFIED {name} size={size} sha256={actual} elapsed={time.perf_counter() - started:.1f}s")

emit("ALL_ASSETS_VERIFIED")
