"""Execute the period comparisons on hand-calculated data, without a server."""
import hashlib
import sqlite3
from contextlib import closing

import pytest

from domain.energy.analysis_context import AnalysisContext, DEFAULT_CONTEXT, Period
from governance.semantic.catalog import catalog, canonical_sql


def scope(start, end, current, last):
    return AnalysisContext(Period.parse(start + "/" + end), Period.parse(current + "/" + last),
                           Period.parse(start + "/" + last))


SPLIT = scope("2027-12-30", "2028-01-10", "2028-01-20", "2028-02-29")


def period_diff(current, previous):
    def ordinal(ym):
        return int(ym[:4]) * 12 + int(ym[-2:])
    return ordinal(current) - ordinal(previous) if previous else None


@pytest.fixture
def execute():
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.create_function("PERIOD_DIFF", 2, period_diff)
        db.executescript("""
            CREATE TABLE v_daily_workshop (
                record_date TEXT, year_month TEXT, workshop_code TEXT, workshop_name TEXT,
                process_type TEXT, tce REAL, co2_t REAL, cost_yuan REAL);
            CREATE TABLE fact_production (record_date TEXT, workshop_code TEXT, output_qty REAL);
            CREATE TABLE dim_workshop (workshop_code TEXT, output_unit TEXT);
            CREATE VIEW v_energy_enriched AS SELECT *, tce*1000 AS std_coal_kgce,
                cost_yuan AS cost, co2_t*1000 AS co2_kg FROM v_daily_workshop;
        """)
        for code in ("A", "B", "C"):
            db.execute("INSERT INTO dim_workshop VALUES (?, '吨')", (code,))
        for day, code, tce, qty in (
            ("2027-12-29", "A", 500, 1),  # outside the analysis period
            ("2027-12-30", "A", 1, 100),
            ("2028-01-10", "A", 4, 200),
            ("2028-01-11", "A", 99, 100),  # gap between the two periods
            ("2028-01-20", "A", 6, 300),
            ("2028-02-29", "A", 1, 200),
            ("2028-03-01", "A", 800, 1),
            ("2028-01-20", "B", 2, 100),  # absent baseline
            ("2027-12-30", "C", 0, 100),  # observed zero, then missing January
            ("2028-02-29", "C", 1, 100),
        ):
            db.execute("INSERT INTO v_daily_workshop VALUES (?,?,?,'同名','生产',?,0,0)",
                       (day, day[:7], code, tce))
            db.execute("INSERT INTO fact_production VALUES (?,?,?)", (day, code, qty))

        def run(key, context=SPLIT):
            statement = next(s for name, s in canonical_sql(context=context).items()
                             if name.startswith(key + "_"))
            return [dict(row) for row in db.execute(statement)]

        yield run


def test_period_energy_and_monthly_intensity_are_different_measures(execute):
    energy = {r["车间编码"]: r for r in execute("Q06")}
    unit = {r["车间编码"]: r for r in execute("Q08")}
    assert energy["A"] == {"车间编码": "A", "车间": "同名", "基准期能耗_tce": 5,
                           "对比期能耗_tce": 7, "变化_pct": 40}
    # Q08 averages (10, 20) and (20, 5). Not the ratio of annual sums.
    assert unit["A"] == {"车间编码": "A", "车间": "同名", "基准期单耗": 15,
                         "对比期单耗": 12.5, "单耗变化_pct": -16.67}
    for code, baseline in (("B", None), ("C", 0)):
        assert unit[code]["基准期单耗"] == energy[code]["基准期能耗_tce"] == baseline
        assert unit[code]["单耗变化_pct"] is energy[code]["变化_pct"] is None
    # Q07 still spans the analysis period, including 11 January.
    assert [r["产量"] for r in execute("Q07") if r["车间编码"] == "A"] == [100, 600, 200]


def test_missing_month_and_zero_previous_never_trigger_an_alert(execute):
    assert [(r["年月"], r["车间编码"]) for r in execute("Q22")] == [("2028-01", "A")]
    p = Period.parse("2028-02-29/2028-02-29")
    ctx = AnalysisContext(None, p, p)
    assert all(r["基准期单耗"] is None for r in execute("Q08", ctx))
    assert execute("Q05", ctx)[0]["上月能耗_tce"] is None
    assert execute("Q22", ctx) == []


def test_period_sql_is_bound_before_window_calculations_and_matches_catalog():
    bound = canonical_sql(context=SPLIT)
    definitions = catalog(context=SPLIT)
    assert len(bound) == len(definitions["queries"]) == 29
    assert definitions["analysis_context"] == SPLIT.periods()
    for entry in definitions["queries"]:
        sql = bound[entry["artifact"][:-4]]
        assert "record_date BETWEEN '2027-12-30' AND '2028-02-29'" in sql
        assert entry["sql_sha256"] == hashlib.sha256(sql.encode()).hexdigest()
        assert not any(token in sql for token in ("2024", "2025", "@baseline_", "@comparison_"))
        if entry["id"] in ("Q25", "Q26", "Q27"):
            assert "FROM period_v_daily_workshop" in sql
            assert "FROM v_unit_energy_" not in sql
    assert [c["name"] for q in catalog()["queries"] if q["id"] == "Q08" for c in q["columns"]] == [
        "车间", "单耗2024", "单耗2025", "单耗同比_pct"]
    assert "单耗2024" in next(v for k, v in canonical_sql(context=DEFAULT_CONTEXT).items()
                            if k.startswith("Q08"))
    assert canonical_sql() == canonical_sql(context=DEFAULT_CONTEXT)


@pytest.mark.db
def test_mysql_all_scoped_queries_with_only_a_leap_day(db_params, tmp_path):
    """Read-only, using the project's existing MySQL sample if available."""
    import pymysql
    from governance.semantic.export import export_all
    from governance.semantic.catalog import query

    day = Period.parse("2024-02-29/2024-02-29")
    ctx = AnalysisContext(None, day, day)
    with pymysql.connect(**db_params, database="industrial_energy", charset="utf8mb4") as conn:
        manifest = export_all(conn, tmp_path, context=ctx)
    assert len(manifest["queries"]) == 29
    assert query("Q01", tmp_path, context=ctx)["rows"][0]["统计天数"] == "1"
    assert {r["日期"] for r in query("Q28", tmp_path, context=ctx)["rows"]} == {"2024-02-29"}
    assert all(not r["基准期单耗"] for r in query("Q08", tmp_path, context=ctx)["rows"])
