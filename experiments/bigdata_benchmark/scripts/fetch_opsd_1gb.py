# -*- coding: utf-8 -*-
"""Fetch ~1.06 GB of public Open Power System Data (OPSD) energy CSVs.

Sources (https://open-power-system-data.org/, CC BY 4.0 / Open Data):
  1. household_data_1min_singleindex.csv  (~850.7 MB) - 1-min load/PV/grid smart-meter records
  2. time_series_60min_singleindex.csv    (~124.3 MB) - 60-min European power load, solar, wind
  3. time_series_15min_singleindex.csv    (~106.9 MB) - 15-min European power load, solar, wind
Total: ~1,082 MB (~1.06 GB).
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime, timezone
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parents[1]
OUT_DIR = BENCH_DIR / "data"
USER_AGENT = "industrial-energy-analysis-research/1.0"

TARGETS = [
    {
        "name": "household_data_1min_singleindex.csv",
        "url": "https://data.open-power-system-data.org/household_data/2020-04-15/household_data_1min_singleindex.csv",
        "package": "opsd-household_data-2020-04-15",
        "doi": "https://doi.org/10.25832/household_data/2020-04-15",
    },
    {
        "name": "time_series_60min_singleindex.csv",
        "url": "https://data.open-power-system-data.org/time_series/2020-10-06/time_series_60min_singleindex.csv",
        "package": "opsd-time_series-2020-10-06",
        "doi": "https://doi.org/10.25832/time_series/2020-10-06",
    },
    {
        "name": "time_series_15min_singleindex.csv",
        "url": "https://data.open-power-system-data.org/time_series/2020-10-06/time_series_15min_singleindex.csv",
        "package": "opsd-time_series-2020-10-06",
        "doi": "https://doi.org/10.25832/time_series/2020-10-06",
    },
]


def make_req(url: str, method: str = "GET") -> urllib.request.Request:
    return urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})


def check_robots(url: str) -> dict:
    parsed = urllib.parse.urlsplit(url)
    robots_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/robots.txt", "", ""))
    status = None
    body = ""
    try:
        with urllib.request.urlopen(make_req(robots_url), timeout=20) as resp:
            status = resp.status
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        status = exc.code
        if status not in (401, 403, 404, 410):
            raise
    if status in (401, 403):
        allowed = False
        interp = "access denied by robots endpoint; stop"
    elif status in (404, 410):
        allowed = True
        interp = "robots.txt unavailable; no crawl rules published"
    else:
        rp = urllib.robotparser.RobotFileParser()
        rp.set_url(robots_url)
        rp.parse(body.splitlines())
        allowed = rp.can_fetch(USER_AGENT, url)
        interp = "allowed by published robots.txt" if allowed else "disallowed"
    return {
        "url": robots_url,
        "http_status": status,
        "allowed": allowed,
        "interpretation": interp,
    }


def download_file(url: str, dest: Path) -> tuple[int, str, float]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Check expected size via HEAD
    expected = None
    try:
        with urllib.request.urlopen(make_req(url, "HEAD"), timeout=20) as r:
            cl = r.headers.get("Content-Length")
            if cl and cl.isdigit():
                expected = int(cl)
    except Exception:
        pass

    if dest.exists() and expected and dest.stat().st_size == expected:
        print(f"Reusing existing {dest.name} ({expected / (1024*1024):.1f} MB)", flush=True)
        h = hashlib.sha256()
        with open(dest, "rb") as f:
            for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
                h.update(chunk)
        return expected, h.hexdigest(), 0.0

    part = dest.with_suffix(dest.suffix + ".part")
    t0 = time.time()
    h = hashlib.sha256()
    total = 0
    last_print = 0.0
    print(f"Starting download: {dest.name} ...", flush=True)
    with urllib.request.urlopen(make_req(url), timeout=120) as resp, open(part, "wb") as f:
        if expected is None:
            cl = resp.headers.get("Content-Length")
            if cl and cl.isdigit():
                expected = int(cl)
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            total += len(chunk)
            now = time.time()
            if now - last_print >= 5.0:
                mb = total / (1024 * 1024)
                speed = mb / max(now - t0, 0.1)
                pct = f" ({total * 100.0 / expected:.1f}%)" if expected else ""
                print(f"  {dest.name}: {mb:.1f} MB{pct} @ {speed:.2f} MB/s", flush=True)
                last_print = now
    if dest.exists():
        dest.unlink()
    part.rename(dest)
    elapsed = time.time() - t0
    print(f"Completed {dest.name}: {total / (1024*1024):.2f} MB in {elapsed:.1f}s ({total/(1024*1024)/max(elapsed,0.1):.2f} MB/s)", flush=True)
    return total, h.hexdigest(), elapsed


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    robots = check_robots(TARGETS[0]["url"])
    print(f"robots.txt check: status={robots['http_status']} allowed={robots['allowed']} ({robots['interpretation']})", flush=True)
    if not robots["allowed"]:
        return 1

    records = []
    total_bytes = 0
    total_sec = 0.0
    for t in TARGETS:
        dest = OUT_DIR / t["name"]
        size_b, sha, sec = download_file(t["url"], dest)
        total_bytes += size_b
        total_sec += sec
        records.append({
            "file": t["name"],
            "package": t["package"],
            "doi": t["doi"],
            "url": t["url"],
            "size_bytes": size_b,
            "size_mb": round(size_b / (1024 * 1024), 2),
            "sha256": sha,
            "download_seconds": round(sec, 2),
        })

    prov = {
        "dataset": "Open Power System Data (OPSD) Multi-Resolution Energy Dataset (~1.06 GB)",
        "source_portal": "https://open-power-system-data.org/",
        "license": "Open Data / CC BY 4.0 (see OPSD package datapackage.json)",
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "robots_check": robots,
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
        "total_gb": round(total_bytes / (1024 ** 3), 3),
        "total_download_seconds": round(total_sec, 2),
        "files": records,
    }
    prov_path = OUT_DIR / "provenance.json"
    prov_path.write_text(json.dumps(prov, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nALL DONE: {prov['total_mb']} MB ({prov['total_gb']} GB) -> {OUT_DIR}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
