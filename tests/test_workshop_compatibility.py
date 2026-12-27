"""Identity and label contracts for the report snapshot."""
from pathlib import Path

import pytest

from apps.report.workshops import Workshops
from domain.energy import report_metrics as metrics
from governance.semantic.consumers import read_artifact
from apps.report import cli as report


def row(code, name):
    return {"车间编码": code, "车间": name}


def test_rename_and_unique_legacy_names():
    directory = Workshops([row("A", "精饰")], [row("A", "表处")])
    assert directory.resolve({"车间": "表处"}) == row("A", "精饰")
    assert directory.resolve(row("A", "陈旧名称")) == row("A", "精饰")
    old = Workshops([{"车间": "焊接"}], [row("B", "焊接")])
    assert old.resolve({"车间": "焊接"}) == row("B", "焊接")


def test_new_deleted_and_ambiguous_workshops():
    directory = Workshops([row("N99", "新增"), row("B", "同名"), row("A", "同名")], [])
    assert directory.resolve({"车间": "新增"})["车间编码"] == "N99"
    assert directory.resolve(row("A", "同名"))["车间"] == "A · 同名"
    with pytest.raises(ValueError, match="唯一"):
        directory.resolve({"车间": "同名"})
    with pytest.raises(ValueError, match="不在 Q03"):
        directory.resolve(row("deleted", "新增"))
    with pytest.raises(ValueError, match="重复"):
        Workshops([row("A", "甲"), row("A", "乙")], [])
    with pytest.raises(ValueError, match="重复"):
        directory.rows([row("B", "同名")] * 2, unique=True)


def test_reused_historical_name_cannot_override_id():
    directory = Workshops([row("A", "新名"), row("B", "旧名")], [row("A", "旧名")])
    with pytest.raises(ValueError, match="唯一"):
        directory.resolve({"车间": "旧名"})
    assert directory.resolve(row("A", "旧名"))["车间"] == "新名"


def test_legacy_cmp_keys_follow_codes_not_display_names():
    def comparison(code, name, n):
        return dict(code=code, name=name, n_fixed=n, n_base=1, n_both=0,
                    fixed_holiday=0, noise_ratio=1, s_raw=0)
    rows = [comparison("W99", "熔炼车间", 90), comparison("W01", "新名称", 7)]
    assert metrics._cmp_named(rows)["cmp_熔炼_fixed"] == 7
    assert metrics._cmp_named(rows[::-1]) == metrics._cmp_named(rows)
    assert "cmp_熔炼_fixed" not in metrics._cmp_named(rows[:1])


@pytest.mark.parametrize("key", ["unit_month", "unit_yoy", "standby", "alerts"])
def test_optional_id_only_for_report_csv(key, tmp_path, monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setattr(report, "OUT_DIR", str(tmp_path))
    name = report.Q[key]
    (tmp_path / name).write_text("车间,车间编码\n重名,W01\n", encoding="utf-8")
    assert report.read(name) == [row("W01", "重名")]
    with pytest.raises(ValueError, match="column"):
        read_artifact(name, tmp_path)


def test_reordered_duplicate_names_keep_separate_totals(monkeypatch):
    monkeypatch.setenv("ENERGY_DATA_BACKEND", "csv")
    monkeypatch.setattr(report, "OUT_DIR", str(Path(__file__).parent / "baseline"))
    original = report.read
    lookup = {r["车间"]: r["车间编码"] for r in original(report.Q["workshops"])}
    baseline = report.build()

    def changed(name):
        rows = original(name)
        if name not in report.Q.values():
            return rows
        for r in rows:
            if "车间" in r:
                code = r.setdefault("车间编码", lookup[r["车间"]])
                if code in ("W01", "W02"):
                    r["车间"] = "同名"
        if name in {report.Q[k] for k in ("workshops", "unit_yoy", "cmp")}:
            rows.reverse()
        return rows

    monkeypatch.setattr(report, "read", changed)
    current = report.build()
    assert current["save_total"] == baseline["save_total"]
    assert current["derived"]["top4_pct"] == baseline["derived"]["top4_pct"]
    for section, field in (("savings", "save"), ("deco", "a"), ("cmp", "n_fixed")):
        for code in ("W01", "W02"):
            old_name = baseline["ws_meta"][code]["name"]
            old = next(r[field] for r in baseline[section] if r["name"] == old_name)
            assert [r[field] for r in current[section] if r["name"] == f"{code} · 同名"] == [old]
