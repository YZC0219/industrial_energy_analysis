"""The default suite must also run in a source tree without evidence/ or output/."""
from __future__ import annotations

import csv
import hashlib

import pytest

from tools import phase1_archive as archive

RAW = "mysql_cdc_business_main_raw_20261001225051.json.gz"
RECONCILIATION = "mysql_cdc_business_main_reconciliation_20261002012039.json"


def _write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream).writerows(rows)


@pytest.fixture
def inventory(tmp_path):
    # Tiny synthetic inventory. The production mapping must not supply its own expectations.
    root, vault = tmp_path / "project", tmp_path / "vault"
    rows = [("Path", "State", "SuggestedClass", "Recommendation"),
            ("output/absent.json", "工作树缺失", "验收证据", "留待核对")]
    manifest = [("source", "category", "target", "bytes", "sha256")]
    for name, category, directory in (
        ("kafka_one.jsonl", "fixture", "tests/fixtures"),
        ("pandas_daily.csv", "evidence", "experiments/evidence/phase1/warehouse"),
        ("engine_comparison.json", "evidence", "experiments/evidence/phase1/warehouse"),
        ("lakehouse_validation.json", "evidence", "experiments/evidence/phase1/warehouse"),
        ("ml_deep_metrics.json", "evidence", "experiments/evidence/phase1/models"),
        (RECONCILIATION, "evidence", "experiments/evidence/phase1/cdc"),
        (RAW, "controlled", "files"),
    ):
        source = f"output/{name}"
        rows.append((source, "在盘", "测试样本" if category == "fixture" else "验收证据",
                     "受控归档" if category == "controlled" else "核实"))
        target = f"{directory}/{name}"
        path = (vault if category == "controlled" else root) / target
        path.parent.mkdir(exist_ok=True, parents=True)
        data = (name + "\n").encode()
        path.write_bytes(data)
        manifest.append((source, category, target, len(data), hashlib.sha256(data).hexdigest()))
    _write(root / "docs/phase1-output.csv", rows)
    _write(root / archive.MANIFEST, manifest)
    return root, vault


def test_archive_coverage_and_report_inputs(inventory, tmp_path, phase1_archive):
    root, _ = inventory
    expected = {"fixture": 1, "evidence": 5}
    if phase1_archive is not None:
        root = archive.ROOT
        assert phase1_archive == (root / archive.MANIFEST).parent
        expected = {"fixture": 2, "evidence": 88}
    staging = tmp_path / "inputs"
    assert archive.verify(root, report_dir=staging) == expected
    assert {p.name for p in staging.iterdir()} == {
        "pandas_daily.csv", "engine_comparison.json", "lakehouse_validation.json", "ml_deep_metrics.json",
    }
    for path in staging.iterdir():
        group = "models" if path.name == "ml_deep_metrics.json" else "warehouse"
        assert path.read_bytes() == (root / "experiments/evidence/phase1" / group / path.name).read_bytes()


def test_validation_precedes_writes_and_never_overwrites(inventory, tmp_path):
    root, vault = inventory
    staging = tmp_path / "stage"
    assert archive.verify(root, archive_root=vault)["controlled"] == 1
    (vault / "files" / RAW).write_bytes(b"x" * (len(RAW) + 1))
    with pytest.raises(ValueError, match="integrity"):
        archive.verify(root, archive_root=vault, report_dir=staging)
    assert not staging.exists()
    staging.mkdir()
    (staging / "pandas_daily.csv").write_bytes(b"current run")
    with pytest.raises(FileExistsError):
        archive.verify(root, report_dir=staging)
    assert list(staging.iterdir()) == [staging / "pandas_daily.csv"]
    assert (staging / "pandas_daily.csv").read_bytes() == b"current run"


@pytest.mark.parametrize("fault", [
    "missing", "changed", "extra", "duplicate", "omitted", "escape", "deferred", "invalid_hash",
])
def test_archive_rejects_invalid_files_and_manifest(inventory, fault):
    root, _ = inventory
    path = root / "experiments/evidence/phase1/warehouse/pandas_daily.csv"
    if fault == "missing":
        path.unlink()
    elif fault == "changed":
        path.write_bytes(path.read_bytes().upper())
    elif fault == "extra":
        (path.parent / "old_backup.gz").write_bytes(b"backup")
    else:
        with (root / archive.MANIFEST).open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
        if fault == "duplicate":
            rows.append(rows[1])
        elif fault == "omitted":
            rows.pop()
        elif fault == "escape":
            rows[1][2] = "../private.json"
        elif fault == "invalid_hash":
            rows[-1][-1] = "lost controlled hash"
        else:
            rows[1][0] = "output/absent.json"
        _write(root / archive.MANIFEST, rows)
    with pytest.raises((ValueError, FileNotFoundError)):
        archive.verify(root)
    assert not (root / "output").exists()


def test_cdc_replay_requires_the_pinned_bytes(inventory):
    root, vault = inventory
    assert archive.cdc_input(root, RECONCILIATION) == (RECONCILIATION + "\n").encode()
    with pytest.raises(FileNotFoundError, match="--archive-root"):
        archive.cdc_input(root, RAW)
    original = (vault / "files" / RAW).read_bytes()
    (root / "output").mkdir()
    (root / "output" / RAW).write_bytes(original)
    assert archive.cdc_input(root, RAW) == original
    (root / "output" / RAW).write_bytes(b"unrelated")
    with pytest.raises(ValueError, match="integrity"):
        archive.cdc_input(root, RAW)
    assert archive.cdc_input(root, RAW, vault) == original
    with pytest.raises(FileNotFoundError):
        archive.cdc_input(root, RAW, vault / "missing")


def test_cutover_rejects_damaged_reconciliation_before_deployment(inventory, monkeypatch):
    from tools import prepare_main_cdc_cutover as cutover

    root, _ = inventory
    (root / "experiments/evidence/phase1/cdc" / RECONCILIATION).write_bytes(b'{"warehouse_projection_eligible":true}')
    monkeypatch.setattr(cutover, "ROOT", root)
    monkeypatch.setattr(cutover, "run", lambda *args: pytest.fail("unexpected deployment command"))
    monkeypatch.setattr(cutover, "mysql", lambda *args: pytest.fail("unexpected database command"))
    with pytest.raises(ValueError, match="integrity"):
        cutover.main()
    assert not (root / "tmp").exists()
