"""Fetch project-aligned real industrial multi-energy, weather, and carbon factor datasets.

All sources are public open-access (CC BY 4.0) with checksum verification and
full provenance recording. Store files under ENERGY_REAL_ROOT or the local data/real directory.
"""
from __future__ import annotations

import csv
import hashlib
import http.client
import io
import json
import os
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

USER_AGENT = "industrial-energy-analysis-research/1.0"
DEFAULT_DATA_ROOT = Path(os.getenv("ENERGY_REAL_ROOT") or Path(__file__).resolve().parents[1] / "data/real")

ZENODO_CN_PARK = {
    "record_id": 13927178,
    "doi": "https://doi.org/10.5281/zenodo.13927178",
    "license": "CC BY 4.0",
    "title": "Data for an IES from a real industrial park (China)",
    "dir": "cn_industrial_park_ies",
    "files": {
        "micro_ele.csv": "74ef6d239cd48d7d233a42869b048175",
        "steam_G.xlsx": "8a6ac97f3907f1bc6391bd4c98a73794",
        "preair_G.xlsx": "a70d5d322672df8be938a850c6d79ffb",
        "steam_P.xlsx": "0b73ec7035a2149543dff6f48bc85b06",
        "preair_P.xlsx": "2f5aff2892f4d64ea0d1a163aa5c76b4",
    },
}

ZENODO_HYBRID_STEAM = {
    "record_id": 15462750,
    "doi": "https://doi.org/10.5281/zenodo.15462750",
    "license": "CC BY 4.0",
    "title": "Hybrid steam-electric industrial energy system input data (2024)",
    "dir": "hybrid_steam_electric_2024",
    "files": {
        "data.csv": "0dc9b6c704c62b2654d0715bf90c546d",
    },
}

WEATHER_TARGETS = {
    "gwangyang_kr_2018": {
        "site": "Gwangyang, South Korea (DAEWOO Steel Industry)",
        "latitude": 34.94,
        "longitude": 127.69,
        "start_date": "2018-01-01",
        "end_date": "2018-12-31",
        "timezone": "Asia/Seoul",
    },
    "konstanz_de_2015_2017": {
        "site": "Konstanz, Germany (OPSD DE_KN Industrial Facilities)",
        "latitude": 47.66,
        "longitude": 9.18,
        "start_date": "2015-10-01",
        "end_date": "2017-05-31",
        "timezone": "Europe/Berlin",
    },
}

OWID_ENERGY_URL = "https://raw.githubusercontent.com/owid/energy-data/master/owid-energy-data.csv"


def file_hashes(path: Path) -> tuple[str, str]:
    md5 = hashlib.md5()
    sha = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            md5.update(chunk)
            sha.update(chunk)
    return md5.hexdigest(), sha.hexdigest()


def download_verified(url: str, target: Path, expected_md5: str | None = None, retries: int = 5) -> dict:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        m, s = file_hashes(target)
        if expected_md5 is None or m == expected_md5:
            return {"file": target.name, "size_bytes": target.stat().st_size, "md5": m, "sha256": s, "cached": True}
    part = target.with_suffix(target.suffix + ".part")
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=120) as resp, part.open("wb") as out:
                if resp.status != 200:
                    raise RuntimeError(f"HTTP {resp.status} for {url}")
                shutil.copyfileobj(resp, out)
            m, s = file_hashes(part)
            if expected_md5 and m != expected_md5:
                part.unlink(missing_ok=True)
                raise RuntimeError(f"MD5 mismatch for {target.name}: expected {expected_md5}, got {m}")
            part.replace(target)
            return {"file": target.name, "size_bytes": target.stat().st_size, "md5": m, "sha256": s, "cached": False}
        except (http.client.HTTPException, urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
            last_err = exc
            part.unlink(missing_ok=True)
            if attempt < retries:
                time.sleep(attempt * 2)
    raise RuntimeError(f"Failed downloading {target.name} after {retries} attempts: {last_err}") from last_err


def fetch_zenodo_bundle(spec: dict, root: Path) -> dict:
    out_dir = root / spec["dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    rid = spec["record_id"]
    records = []
    for fname, expected_md5 in spec["files"].items():
        url = f"https://zenodo.org/api/records/{rid}/files/{urllib.parse.quote(fname)}/content"
        info = download_verified(url, out_dir / fname, expected_md5)
        info["url"] = url
        records.append(info)
        print(f"[Zenodo {rid}] {fname}: {info['size_bytes']:,} bytes (md5 OK, cached={info['cached']})")
    prov = {
        "title": spec["title"],
        "doi": spec["doi"],
        "license": spec["license"],
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "files": records,
    }
    (out_dir / "provenance.json").write_text(json.dumps(prov, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return prov


def fetch_open_meteo_weather(root: Path) -> dict:
    ctx_dir = root / "context"
    ctx_dir.mkdir(parents=True, exist_ok=True)
    summary = {}
    for key, cfg in WEATHER_TARGETS.items():
        target = ctx_dir / f"weather_{key}.csv"
        params = urllib.parse.urlencode({
            "latitude": cfg["latitude"],
            "longitude": cfg["longitude"],
            "start_date": cfg["start_date"],
            "end_date": cfg["end_date"],
            "daily": "temperature_2m_mean,temperature_2m_max,temperature_2m_min",
            "timezone": cfg["timezone"],
        })
        url = f"https://archive-api.open-meteo.com/v1/archive?{params}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        daily = payload["daily"]
        rows = list(zip(daily["time"], daily["temperature_2m_mean"], daily["temperature_2m_max"], daily["temperature_2m_min"]))
        with target.open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["record_date", "avg_temperature", "max_temperature", "min_temperature"])
            for r in rows:
                w.writerow([r[0], "" if r[1] is None else round(float(r[1]), 2), "" if r[2] is None else round(float(r[2]), 2), "" if r[3] is None else round(float(r[3]), 2)])
        _, sha = file_hashes(target)
        summary[key] = {"site": cfg["site"], "rows": len(rows), "file": target.name, "sha256": sha, "source_url": url}
        print(f"[Open-Meteo] {key}: {len(rows)} daily weather rows saved")
    prov = {
        "source": "Open-Meteo Historical Weather API (ERA5 Reanalysis)",
        "license": "CC BY 4.0",
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "datasets": summary,
    }
    (ctx_dir / "weather_provenance.json").write_text(json.dumps(prov, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return prov


def fetch_owid_carbon_factors(root: Path) -> dict:
    ctx_dir = root / "context"
    ctx_dir.mkdir(parents=True, exist_ok=True)
    raw_csv = ctx_dir / "owid-energy-data.csv"
    target = ctx_dir / "grid_carbon_factors.json"
    info = download_verified(OWID_ENERGY_URL, raw_csv, expected_md5=None)
    want_iso = {"CHN", "DEU", "KOR", "GBR"}
    factors: dict[str, dict[str, float]] = {c: {} for c in want_iso}
    with raw_csv.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            iso = row.get("iso_code", "")
            if iso not in want_iso:
                continue
            yr = row.get("year", "")
            ci = row.get("carbon_intensity_elec", "")
            if yr and ci and 2015 <= int(yr) <= 2025:
                # OWID carbon_intensity_elec is in gCO2eq/kWh -> convert to kgCO2/kWh
                factors[iso][yr] = round(float(ci) / 1000.0, 4)
    out = {
        "source": "Our World in Data / Ember Electricity Carbon Intensity",
        "url": OWID_ENERGY_URL,
        "license": "CC BY 4.0",
        "unit": "kgCO2/kWh",
        "source_csv_sha256": info["sha256"],
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "factors_by_iso_year": factors,
    }
    target.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[OWID] Grid carbon factors saved for {list(factors.keys())}: {factors}")
    return out


def main() -> None:
    fetch_zenodo_bundle(ZENODO_CN_PARK, DEFAULT_DATA_ROOT)
    fetch_zenodo_bundle(ZENODO_HYBRID_STEAM, DEFAULT_DATA_ROOT)
    fetch_open_meteo_weather(DEFAULT_DATA_ROOT)
    fetch_owid_carbon_factors(DEFAULT_DATA_ROOT)


if __name__ == "__main__":
    main()
