"""Unit & contract tests for the project-aligned real industrial data fetcher and ingestion adapter."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from tools.fetch_real_park_and_context import (
    WEATHER_TARGETS,
    ZENODO_CN_PARK,
    ZENODO_HYBRID_STEAM,
    file_hashes,
)
from tools.ingest_real_plants import (
    FLYNN_WORKSHOP_MAP,
    load_carbon_factors,
    load_weather_map,
)


def test_real_fetch_specs_have_checksums_and_cc_by_licenses():
    for spec in (ZENODO_CN_PARK, ZENODO_HYBRID_STEAM):
        assert spec["license"] == "CC BY 4.0"
        assert spec["doi"].startswith("https://doi.org/10.5281/zenodo.")
        assert spec["files"]
        for fname, md5_hex in spec["files"].items():
            assert len(md5_hex) == 32 and all(c in "0123456789abcdef" for c in md5_hex), fname
    assert {"gwangyang_kr_2018", "konstanz_de_2015_2017"} <= set(WEATHER_TARGETS)


def test_flynn_workshop_mapping_covers_production_and_utility_boundary():
    ws_codes = {v[0] for v in FLYNN_WORKSHOP_MAP.values()}
    assert ws_codes == {"F25_PRS", "F25_MIX", "F25_AUT", "F25_UTL"}
    for ws_code in ws_codes:
        assert len(ws_code) <= 8
    # Utilities/CompressedAir/HVAC must map to 公用工程 so net-energy exclusion works accurately
    for asset_type in ("CompressedAir", "HVAC_AHU", "HVAC_HeatPump", "Utilities", "Electrical_Distribution"):
        assert FLYNN_WORKSHOP_MAP[asset_type][2] == "公用工程"
    for asset_type in ("Press_Main", "ProcessMixing", "Automation_Robot"):
        assert FLYNN_WORKSHOP_MAP[asset_type][2] != "公用工程"


def test_weather_and_carbon_factor_loaders_handle_missing_and_valid_files(tmp_path: Path):
    assert load_weather_map(tmp_path / "missing.csv") == {}
    assert load_carbon_factors(tmp_path / "missing.json") == {}

    weather_csv = tmp_path / "weather.csv"
    with weather_csv.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["record_date", "avg_temperature", "max_temperature", "min_temperature"])
        w.writerow(["2018-01-01", "1.25", "5.0", "-2.1"])
        w.writerow(["2018-01-02", "", "4.0", "-1.0"])
    loaded_w = load_weather_map(weather_csv)
    assert loaded_w == {"2018-01-01": 1.25}

    md5_h, sha_h = file_hashes(weather_csv)
    assert len(md5_h) == 32 and len(sha_h) == 64

    carbon_json = tmp_path / "carbon.json"
    carbon_json.write_text(
        json.dumps({"factors_by_iso_year": {"KOR": {"2018": 0.5188}, "DEU": {"2024": 0.3364}}}),
        encoding="utf-8",
    )
    loaded_c = load_carbon_factors(carbon_json)
    assert loaded_c["KOR"]["2018"] == 0.5188
    assert loaded_c["DEU"]["2024"] == 0.3364
