"""Verify the frozen Phase 1 inventory and optionally prepare a baseline report."""
from __future__ import annotations

import argparse
import csv
import hashlib
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = Path("experiments/evidence/phase1/manifest.csv")
REPORT_INPUTS = {"engine_comparison.json", "lakehouse_validation.json",
                 "pandas_daily.csv", "ml_deep_metrics.json"}


def _read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _destination(item):
    source = item["Path"]
    if not re.fullmatch(r"output/[A-Za-z0-9_][A-Za-z0-9_.-]*", source):
        raise ValueError(f"Invalid inventory source: {source}")
    name = Path(source).name
    if item["Recommendation"].startswith("受控归档"):
        return "controlled", f"files/{name}"
    if item["SuggestedClass"] == "测试样本":
        return "fixture", f"tests/fixtures/{name}"
    if item["SuggestedClass"] != "验收证据" or name.endswith((".gz", ".log", ".zip")):
        raise ValueError(f"Review classification: {source}")
    if name.startswith("mysql_cdc_"):
        group = "cdc"
    elif name.startswith(("kafka_", "streaming_")):
        group = "streaming"
    elif name.startswith(("phase4_", "metabase_")):
        group = "bi"
    elif name in ("ml_deep_metrics.json", "attribution_eval_online.json"):
        group = "models"
    else:
        group = "warehouse"
    return "evidence", f"experiments/evidence/phase1/{group}/{name}"


def _index(root):
    """Constrain the manifest to the reviewed on-disk set, never scan output/."""
    expected = {row["Path"]: _destination(row)
                for row in _read_csv(root / "docs/phase1-output.csv") if row["State"] == "在盘"}
    entries = {}
    for row in _read_csv(root / MANIFEST):
        source = row["source"]
        if source in entries or expected.get(source) != (row["category"], row["target"]):
            raise ValueError(f"Duplicate or unexpected mapping: {source}")
        # Validate the external inventory even on a machine without the private files.
        if not re.fullmatch(r"[0-9a-f]{64}", row["sha256"] or "") or not (row["bytes"] or "").isdigit():
            raise ValueError(f"Invalid archive metadata: {source}")
        entries[source] = row
    if not entries or entries.keys() != expected.keys():
        raise ValueError(f"Incomplete manifest: {sorted(expected.keys() - entries.keys())}")
    return entries


def _checked_bytes(directory, relative, entry):
    path = directory.resolve() / relative
    if path.resolve() != path or not path.is_file():
        raise FileNotFoundError(f"Missing or redirected archive file: {relative}")
    content = path.read_bytes()
    if len(content) != int(entry["bytes"]) or hashlib.sha256(content).hexdigest() != entry["sha256"]:
        raise ValueError(f"Archive integrity check failed: {relative}")
    return content


def cdc_input(root, name, archive_root=None):
    """Read a pinned CDC capture. A legacy working copy must match its original hash."""
    source = f"output/{name}"
    entry = _index(root)[source]
    if entry["category"] == "controlled":
        if archive_root is None:
            if not (root / source).exists():
                raise FileNotFoundError(f"{name} requires --archive-root or the original {source}")
            return _checked_bytes(root, source, entry)
        return _checked_bytes(archive_root, entry["target"], entry)
    if (root / source).exists():
        return _checked_bytes(root, source, entry)
    return _checked_bytes(root, entry["target"], entry)


def verify(root=ROOT, *, archive_root=None, report_dir=None):
    entries = _index(root)
    checked = Counter()
    inputs = {}
    registered = {row["target"] for row in entries.values() if row["category"] == "evidence"}
    files = {p.relative_to(root).as_posix() for p in (root / MANIFEST.parent).rglob("*")
             if p.is_file() and p != root / MANIFEST}
    if files - registered:
        raise ValueError(f"Unregistered evidence: {sorted(files - registered)}")
    for entry in entries.values():
        category = entry["category"]
        directory = archive_root if category == "controlled" else root
        if directory is None:
            continue
        content = _checked_bytes(directory, entry["target"], entry)
        checked[category] += 1
        name = Path(entry["target"]).name
        if category == "evidence" and name in REPORT_INPUTS:
            inputs[name] = content
    if report_dir is not None:
        if inputs.keys() != REPORT_INPUTS:
            raise ValueError("Incomplete baseline report inputs")
        report_dir.mkdir(parents=True, exist_ok=True)
        if any(report_dir.iterdir()):
            raise FileExistsError(f"Report directory must be empty: {report_dir}")
        for name, content in inputs.items():
            with (report_dir / name).open("xb") as stream:
                stream.write(content)
    return checked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-root", type=Path, help="Also verify controlled files in ROOT/files/")
    parser.add_argument("--report-dir", type=Path, help="Write four baseline inputs to an empty directory")
    args = parser.parse_args()
    try:
        checked = verify(archive_root=args.archive_root, report_dir=args.report_dir)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    controlled = checked["controlled"] if args.archive_root else "not checked"
    print(f'Verified fixtures={checked["fixture"]} evidence={checked["evidence"]} controlled={controlled}')


if __name__ == "__main__":
    main()
