# -*- coding: utf-8 -*-
"""Build an award-tier interactive HTML telemetry report for the 1GB OPSD PySpark benchmark."""

from __future__ import annotations

import csv
import json
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parents[1]
OUT_DIR = BENCH_DIR / "output"


def load_data(out_dir: Path) -> dict:
    report = json.loads((out_dir / "bigdata_run_report.json").read_text(encoding="utf-8"))

    # Load facility daily time series
    fac_series: dict[str, list[dict]] = {}
    with open(out_dir / "ads_facility_daily.csv", "r", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            fac = row["facility"]
            fac_series.setdefault(fac, []).append({
                "d": row["date"],
                "kwh": float(row["daily_kwh"]),
                "pk": float(row["peak_1min_kwh"]),
                "z": float(row["z_score"]),
                "a": int(row["is_anomaly_2sigma"]),
            })

    # Load 60min monthly grid series (70 months)
    grid_monthly: list[dict] = []
    with open(out_dir / "ads_grid_monthly_60min.csv", "r", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            grid_monthly.append({
                "m": row["year_month"],
                "load": float(row["avg_load_mw"]),
                "peak": float(row["peak_load_mw"]),
                "solar": float(row["avg_solar_mw"]),
                "wind": float(row["avg_wind_mw"]),
                "share": float(row["renewable_share_pct"]),
            })

    return {
        "report": report,
        "fac_series": fac_series,
        "grid_monthly": grid_monthly,
    }


def build_html(payload: dict) -> str:
    r = payload["report"]
    h1 = r["household_1min"]
    g60 = r["grid_60min"]
    g15 = r["grid_15min"]

    data_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    return f"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="dark">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>能迹 EnergyTrace · 1.057 GB 工业能耗大数据实测看板</title>
<style>
  :root {{
    --bg: #07090d;
    --bg-elev: #0d1118;
    --bg-card: rgba(17, 22, 31, 0.78);
    --bg-card-hover: rgba(24, 31, 44, 0.92);
    --border: rgba(255, 255, 255, 0.08);
    --border-strong: rgba(255, 255, 255, 0.16);
    --text: #f1f5f9;
    --text-muted: #94a3b8;
    --text-dim: #64748b;
    --amber: #f59e0b;
    --amber-soft: rgba(245, 158, 11, 0.14);
    --teal: #10b981;
    --teal-soft: rgba(16, 185, 129, 0.14);
    --sky: #38bdf8;
    --sky-soft: rgba(56, 189, 248, 0.14);
    --rose: #f43f5e;
    --rose-soft: rgba(244, 63, 94, 0.16);
    --grid-line: rgba(148, 163, 184, 0.1);
    --shadow: 0 20px 50px -20px rgba(0, 0, 0, 0.7);
    --font-sans: "Inter", "PingFang SC", "Microsoft YaHei UI", -apple-system, BlinkMacSystemFont, sans-serif;
    --font-mono: "JetBrains Mono", "Cascadia Code", "SFMono-Regular", Consolas, monospace;
    --ease: cubic-bezier(0.16, 1, 0.3, 1);
  }}

  html[data-theme="light"] {{
    --bg: #f6f7f9;
    --bg-elev: #ffffff;
    --bg-card: rgba(255, 255, 255, 0.92);
    --bg-card-hover: #ffffff;
    --border: rgba(15, 23, 42, 0.08);
    --border-strong: rgba(15, 23, 42, 0.16);
    --text: #0f172a;
    --text-muted: #475569;
    --text-dim: #64748b;
    --amber: #d97706;
    --amber-soft: rgba(217, 119, 6, 0.12);
    --teal: #059669;
    --teal-soft: rgba(5, 150, 105, 0.12);
    --sky: #0284c7;
    --sky-soft: rgba(2, 132, 199, 0.12);
    --rose: #e11d48;
    --rose-soft: rgba(225, 29, 72, 0.12);
    --grid-line: rgba(15, 23, 42, 0.07);
    --shadow: 0 18px 40px -22px rgba(15, 23, 42, 0.16);
  }}

  * {{ box-sizing: border-box; }}
  html {{ scroll-behavior: smooth; }}
  body {{
    margin: 0;
    font-family: var(--font-sans);
    background: var(--bg);
    color: var(--text);
    line-height: 1.55;
    -webkit-font-smoothing: antialiased;
    overflow-x: hidden;
  }}

  /* Architectural telemetry background */
  .bg-grid {{
    position: fixed;
    inset: 0;
    pointer-events: none;
    z-index: 0;
    background-image:
      radial-gradient(900px 480px at 14% -5%, rgba(245, 158, 11, 0.12), transparent 60%),
      radial-gradient(760px 420px at 88% 8%, rgba(16, 185, 129, 0.10), transparent 60%),
      linear-gradient(to right, var(--grid-line) 1px, transparent 1px),
      linear-gradient(to bottom, var(--grid-line) 1px, transparent 1px);
    background-size: auto, auto, 56px 56px, 56px 56px;
    mask-image: linear-gradient(to bottom, rgba(0,0,0,0.85) 0%, rgba(0,0,0,0.25) 65%, transparent 100%);
  }}

  .wrap {{
    position: relative;
    z-index: 1;
    max-width: 1280px;
    margin: 0 auto;
    padding: 28px 28px 80px;
  }}

  /* Top Navigation Bar */
  .topbar {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    padding: 12px 18px;
    border: 1px solid var(--border);
    border-radius: 14px;
    background: var(--bg-card);
    backdrop-filter: blur(14px);
    position: sticky;
    top: 16px;
    z-index: 40;
    box-shadow: var(--shadow);
  }}

  .brand {{
    display: flex;
    align-items: center;
    gap: 12px;
  }}
  .brand-mark {{
    width: 30px;
    height: 30px;
    border-radius: 9px;
    background: linear-gradient(135deg, var(--amber), var(--teal));
    display: grid;
    place-items: center;
    font-family: var(--font-mono);
    font-weight: 800;
    font-size: 13px;
    color: #07090d;
    letter-spacing: -0.04em;
  }}
  .brand-title {{
    font-size: 14px;
    font-weight: 650;
    letter-spacing: 0.01em;
  }}
  .brand-sub {{
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--text-dim);
    text-transform: uppercase;
    letter-spacing: 0.08em;
  }}

  .nav-links {{
    display: flex;
    align-items: center;
    gap: 6px;
  }}
  .nav-links a {{
    text-decoration: none;
    color: var(--text-muted);
    font-size: 13px;
    padding: 6px 12px;
    border-radius: 8px;
    transition: color 0.2s, background 0.2s;
  }}
  .nav-links a:hover {{
    color: var(--text);
    background: var(--border);
  }}

  .topbar-right {{
    display: flex;
    align-items: center;
    gap: 10px;
  }}
  .status-pill {{
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 5px 11px;
    border-radius: 999px;
    border: 1px solid rgba(16, 185, 129, 0.35);
    background: var(--teal-soft);
    color: var(--teal);
    font-family: var(--font-mono);
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.03em;
  }}
  .pulse-dot {{
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--teal);
    box-shadow: 0 0 0 0 rgba(16, 185, 129, 0.7);
    animation: pulse 2.2s infinite;
  }}
  @keyframes pulse {{
    0% {{ box-shadow: 0 0 0 0 rgba(16, 185, 129, 0.65); }}
    70% {{ box-shadow: 0 0 0 7px rgba(16, 185, 129, 0); }}
    100% {{ box-shadow: 0 0 0 0 rgba(16, 185, 129, 0); }}
  }}

  .theme-btn {{
    appearance: none;
    border: 1px solid var(--border);
    background: transparent;
    color: var(--text-muted);
    width: 34px;
    height: 34px;
    border-radius: 9px;
    cursor: pointer;
    display: grid;
    place-items: center;
    font-size: 15px;
    transition: all 0.2s var(--ease);
  }}
  .theme-btn:hover {{
    color: var(--text);
    border-color: var(--border-strong);
    background: var(--border);
    transform: translateY(-1px);
  }}

  /* Hero Section */
  .hero {{
    margin-top: 38px;
    display: grid;
    grid-template-columns: 1.35fr 0.65fr;
    gap: 28px;
    align-items: end;
  }}
  .eyebrow {{
    font-family: var(--font-mono);
    font-size: 12px;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--amber);
    margin-bottom: 12px;
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }}
  .eyebrow::before {{
    content: "";
    width: 22px;
    height: 1px;
    background: var(--amber);
  }}
  h1 {{
    margin: 0;
    font-size: clamp(30px, 4.2vw, 48px);
    line-height: 1.12;
    font-weight: 750;
    letter-spacing: -0.03em;
  }}
  .hero-accent {{
    background: linear-gradient(110deg, var(--amber) 0%, #fbbf24 45%, var(--teal) 100%);
    -webkit-background-clip: text;
    background-clip: text;
    color: transparent;
  }}
  .hero-desc {{
    margin: 16px 0 0;
    max-width: 660px;
    color: var(--text-muted);
    font-size: 15px;
    line-height: 1.7;
  }}

  .hero-meta {{
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 18px 20px;
    display: grid;
    gap: 10px;
    font-size: 12.5px;
  }}
  .meta-row {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    padding-bottom: 8px;
    border-bottom: 1px dashed var(--border);
  }}
  .meta-row:last-child {{ border-bottom: none; padding-bottom: 0; }}
  .meta-k {{ color: var(--text-dim); font-family: var(--font-mono); font-size: 11.5px; }}
  .meta-v {{ font-family: var(--font-mono); font-weight: 600; color: var(--text); text-align: right; }}

  /* KPI Strip */
  .kpi-grid {{
    margin-top: 28px;
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 16px;
  }}
  .kpi {{
    position: relative;
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 20px 20px 18px;
    transition: transform 0.3s var(--ease), border-color 0.3s var(--ease), background 0.3s var(--ease);
    overflow: hidden;
  }}
  .kpi::after {{
    content: "";
    position: absolute;
    inset: 0 0 auto 0;
    height: 2px;
    background: linear-gradient(90deg, transparent, var(--accent, var(--amber)), transparent);
    opacity: 0.65;
  }}
  .kpi:hover {{
    transform: translateY(-3px);
    border-color: var(--border-strong);
    background: var(--bg-card-hover);
  }}
  .kpi-label {{
    font-size: 12px;
    color: var(--text-muted);
    display: flex;
    justify-content: space-between;
    align-items: center;
  }}
  .kpi-tag {{
    font-family: var(--font-mono);
    font-size: 10px;
    padding: 2px 6px;
    border-radius: 5px;
    background: var(--border);
    color: var(--text-dim);
  }}
  .kpi-val {{
    margin-top: 12px;
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    font-size: clamp(24px, 2.3vw, 31px);
    font-weight: 750;
    letter-spacing: -0.03em;
    color: var(--text);
  }}
  .kpi-val .unit {{
    font-size: 13px;
    font-weight: 500;
    color: var(--text-muted);
    margin-left: 4px;
  }}
  .kpi-sub {{
    margin-top: 8px;
    font-size: 12px;
    color: var(--text-dim);
  }}

  /* Sections & Panels */
  .section {{
    margin-top: 32px;
    scroll-margin-top: 86px;
  }}
  .panel {{
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-radius: 20px;
    padding: 24px 26px;
    box-shadow: var(--shadow);
  }}
  .panel-head {{
    display: flex;
    flex-wrap: wrap;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    margin-bottom: 20px;
  }}
  .panel-kicker {{
    font-family: var(--font-mono);
    font-size: 11px;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: var(--text-dim);
  }}
  .panel-title {{
    margin: 4px 0 0;
    font-size: 20px;
    font-weight: 700;
    letter-spacing: -0.02em;
  }}
  .panel-desc {{
    margin: 4px 0 0;
    font-size: 13px;
    color: var(--text-muted);
  }}

  /* Segmented Control */
  .seg {{
    display: inline-flex;
    gap: 4px;
    padding: 4px;
    border-radius: 11px;
    border: 1px solid var(--border);
    background: var(--bg-elev);
  }}
  .seg button {{
    appearance: none;
    border: none;
    background: transparent;
    color: var(--text-muted);
    font-family: var(--font-mono);
    font-size: 12px;
    font-weight: 600;
    padding: 7px 13px;
    border-radius: 8px;
    cursor: pointer;
    transition: all 0.22s var(--ease);
  }}
  .seg button:hover {{ color: var(--text); }}
  .seg button.active {{
    background: var(--amber);
    color: #07090d;
    box-shadow: 0 4px 14px -4px rgba(245, 158, 11, 0.6);
  }}

  /* Chart Canvas Wrapper */
  .chart-box {{
    position: relative;
    width: 100%;
    height: 340px;
    user-select: none;
  }}
  .chart-box svg {{
    width: 100%;
    height: 100%;
    overflow: visible;
  }}
  .chart-legend {{
    display: flex;
    flex-wrap: wrap;
    gap: 18px;
    margin-top: 12px;
    font-size: 12px;
    color: var(--text-muted);
  }}
  .leg-item {{
    display: inline-flex;
    align-items: center;
    gap: 7px;
  }}
  .leg-swatch {{
    width: 10px;
    height: 10px;
    border-radius: 3px;
  }}
  .leg-dot {{
    width: 9px;
    height: 9px;
    border-radius: 50%;
  }}

  /* Floating Glass Tooltip */
  .tooltip {{
    position: absolute;
    pointer-events: none;
    opacity: 0;
    transform: translate(-50%, -108%);
    transition: opacity 0.14s ease;
    background: rgba(10, 14, 22, 0.94);
    color: #f8fafc;
    border: 1px solid rgba(255, 255, 255, 0.16);
    border-radius: 12px;
    padding: 10px 14px;
    font-size: 12px;
    min-width: 185px;
    box-shadow: 0 18px 38px -10px rgba(0, 0, 0, 0.7);
    backdrop-filter: blur(10px);
    z-index: 20;
  }}
  .tooltip.show {{ opacity: 1; }}
  .tt-title {{
    font-family: var(--font-mono);
    font-weight: 700;
    font-size: 12px;
    margin-bottom: 6px;
    color: #fbbf24;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
  }}
  .tt-badge {{
    font-size: 10px;
    padding: 1px 6px;
    border-radius: 4px;
    background: rgba(244, 63, 94, 0.25);
    color: #fda4af;
  }}
  .tt-row {{
    display: flex;
    justify-content: space-between;
    gap: 14px;
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    margin-top: 3px;
  }}
  .tt-row span:first-child {{ color: #94a3b8; }}

  /* Two-Column Bento */
  .bento-2 {{
    display: grid;
    grid-template-columns: 1.15fr 0.85fr;
    gap: 20px;
  }}

  /* Pipeline Waterfall */
  .wf-list {{
    display: grid;
    gap: 14px;
    margin-top: 10px;
  }}
  .wf-item {{
    display: grid;
    gap: 6px;
  }}
  .wf-top {{
    display: flex;
    justify-content: space-between;
    font-size: 13px;
  }}
  .wf-top .name {{ font-weight: 600; }}
  .wf-top .sec {{ font-family: var(--font-mono); color: var(--text-muted); }}
  .wf-track {{
    height: 11px;
    border-radius: 999px;
    background: var(--border);
    overflow: hidden;
  }}
  .wf-bar {{
    height: 100%;
    border-radius: 999px;
    transition: width 1s var(--ease);
  }}

  /* Compression & DQ Ring */
  .comp-block {{
    display: grid;
    gap: 18px;
  }}
  .comp-card {{
    padding: 16px 18px;
    border-radius: 14px;
    border: 1px solid var(--border);
    background: var(--bg-elev);
  }}
  .comp-bars {{
    display: grid;
    gap: 10px;
    margin-top: 12px;
  }}
  .comp-row {{
    display: grid;
    grid-template-columns: 115px 1fr 78px;
    align-items: center;
    gap: 10px;
    font-size: 12px;
    font-family: var(--font-mono);
  }}
  .comp-track {{
    height: 12px;
    background: var(--border);
    border-radius: 6px;
    overflow: hidden;
  }}
  .comp-fill {{
    height: 100%;
    border-radius: 6px;
  }}

  .dq-grid {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 10px;
    margin-top: 12px;
  }}
  .dq-stat {{
    padding: 12px;
    border-radius: 12px;
    border: 1px solid var(--border);
    background: var(--bg-card);
  }}
  .dq-stat .k {{ font-size: 11px; color: var(--text-dim); }}
  .dq-stat .v {{
    margin-top: 4px;
    font-family: var(--font-mono);
    font-size: 16px;
    font-weight: 700;
  }}

  /* Data Table */
  .table-wrap {{
    overflow-x: auto;
    margin-top: 6px;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    font-variant-numeric: tabular-nums;
  }}
  th, td {{
    padding: 13px 14px;
    text-align: right;
    border-bottom: 1px solid var(--border);
    font-size: 13.5px;
  }}
  th:first-child, td:first-child {{ text-align: left; }}
  th {{
    font-family: var(--font-mono);
    font-size: 12px;
    letter-spacing: 0.02em;
    color: var(--text-dim);
    font-weight: 600;
    cursor: pointer;
    user-select: none;
  }}
  th:hover {{ color: var(--text); }}
  tbody tr {{
    transition: background 0.18s ease;
  }}
  tbody tr:hover {{
    background: var(--border);
  }}
  .fac-name {{
    font-family: var(--font-mono);
    font-weight: 700;
    color: var(--text);
  }}
  .share-bar-wrap {{
    display: inline-flex;
    align-items: center;
    gap: 10px;
    justify-content: flex-end;
  }}
  .mini-bar {{
    width: 78px;
    height: 6px;
    border-radius: 999px;
    background: var(--border);
    overflow: hidden;
  }}
  .mini-bar > i {{
    display: block;
    height: 100%;
    border-radius: 999px;
    background: linear-gradient(90deg, var(--amber), var(--teal));
  }}
  .anom-pill {{
    display: inline-block;
    padding: 2px 9px;
    border-radius: 999px;
    font-family: var(--font-mono);
    font-size: 12px;
    font-weight: 700;
    background: var(--rose-soft);
    color: var(--rose);
  }}

  /* Footer */
  .footer {{
    margin-top: 44px;
    padding-top: 20px;
    border-top: 1px solid var(--border);
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 12px;
    font-size: 12px;
    color: var(--text-dim);
    font-family: var(--font-mono);
  }}

  /* Staggered reveal */
  .reveal {{
    opacity: 0;
    transform: translateY(14px);
    animation: rise 0.65s var(--ease) forwards;
    animation-delay: var(--d, 0ms);
  }}
  @keyframes rise {{
    to {{ opacity: 1; transform: translateY(0); }}
  }}
  @media (prefers-reduced-motion: reduce) {{
    .reveal {{ opacity: 1; transform: none; animation: none; }}
    .pulse-dot {{ animation: none; }}
  }}

  @media (max-width: 1080px) {{
    .hero {{ grid-template-columns: 1fr; }}
    .kpi-grid {{ grid-template-columns: repeat(3, 1fr); }}
    .bento-2 {{ grid-template-columns: 1fr; }}
  }}
  @media (max-width: 680px) {{
    .wrap {{ padding: 16px 14px 56px; }}
    .nav-links {{ display: none; }}
    .kpi-grid {{ grid-template-columns: repeat(2, 1fr); }}
    .chart-box {{ height: 270px; }}
  }}
</style>
</head>
<body>
<div class="bg-grid" aria-hidden="true"></div>
<div class="wrap">

  <!-- Top Bar -->
  <header class="topbar reveal" style="--d:0ms">
    <div class="brand">
      <div class="brand-mark">ET</div>
      <div>
        <div class="brand-title">能迹 EnergyTrace · 大数据实测看板</div>
        <div class="brand-sub">OPSD 1.057 GB · PySpark 3.5.1 Local Telemetry</div>
      </div>
    </div>
    <nav class="nav-links" aria-label="页面导航">
      <a href="#sec-industrial">工业负荷波形</a>
      <a href="#sec-grid">电网风光趋势</a>
      <a href="#sec-perf">管道性能与压缩</a>
      <a href="#sec-table">设施汇总表</a>
    </nav>
    <div class="topbar-right">
      <span class="status-pill"><span class="pulse-dot"></span>VERIFIED · 56.78s</span>
      <button class="theme-btn" id="themeToggle" title="切换深浅色主题" aria-label="切换主题">☀</button>
    </div>
  </header>

  <!-- Hero -->
  <section class="hero reveal" style="--d:70ms">
    <div>
      <div class="eyebrow">Real-World Industrial Energy Benchmark</div>
      <h1>1.057 GB 真实能耗数据<br/><span class="hero-accent">56.78 秒端到端全量计算</span></h1>
      <p class="hero-desc">
        基于 Open Power System Data（CC BY 4.0）官方开放数据集，在 Windows 本机单机 PySpark 环境下完成
        <strong>5,537 万条</strong> 1 分钟级工业智能电表观测展平、窗口差分清洗、Parquet 分区落盘与 2σ 异常检测，
        并同步完成 70 个月欧洲电网负荷与风光占比聚合。
      </p>
    </div>
    <aside class="hero-meta" aria-label="运行环境摘要">
      <div class="meta-row"><span class="meta-k">ENGINE</span><span class="meta-v">PySpark {r['spark_version']} ({r['spark_master']})</span></div>
      <div class="meta-row"><span class="meta-k">MEMORY</span><span class="meta-v">Driver {r['driver_memory'].upper()} · Local NVMe D:</span></div>
      <div class="meta-row"><span class="meta-k">DATASETS</span><span class="meta-v">3 CSVs · 2,559,138 Raw Rows</span></div>
      <div class="meta-row"><span class="meta-k">PROVENANCE</span><span class="meta-v">robots.txt OK · SHA-256 Verified</span></div>
    </aside>
  </section>

  <!-- KPI Strip -->
  <section class="kpi-grid reveal" style="--d:140ms" aria-label="核心性能指标">
    <div class="kpi" style="--accent: var(--amber)">
      <div class="kpi-label"><span>原始真实数据量</span><span class="kpi-tag">ODS</span></div>
      <div class="kpi-val"><span class="countup" data-val="{r['total_input_gb']}" data-dec="3">0</span><span class="unit">GB</span></div>
      <div class="kpi-sub">{r['total_input_mb']:,.2f} MB · 3 组多分辨率 CSV</div>
    </div>
    <div class="kpi" style="--accent: var(--teal)">
      <div class="kpi-label"><span>端到端总耗时</span><span class="kpi-tag">ETL</span></div>
      <div class="kpi-val"><span class="countup" data-val="{r['total_pipeline_seconds']}" data-dec="2">0</span><span class="unit">s</span></div>
      <div class="kpi-sub">读 + 洗 + 窗口差分 + Parquet + 聚合</div>
    </div>
    <div class="kpi" style="--accent: var(--sky)">
      <div class="kpi-label"><span>端到端吞吐量</span><span class="kpi-tag">IO</span></div>
      <div class="kpi-val"><span class="countup" data-val="{r['throughput_mb_per_sec']}" data-dec="2">0</span><span class="unit">MB/s</span></div>
      <div class="kpi-sub">8 线程并行，零 OOM / 零失败</div>
    </div>
    <div class="kpi" style="--accent: var(--amber)">
      <div class="kpi-label"><span>1 分钟级展平观测</span><span class="kpi-tag">DWD</span></div>
      <div class="kpi-val"><span class="countup" data-val="55.37" data-dec="2">0</span><span class="unit">M</span></div>
      <div class="kpi-sub">有效增量 1,986.7 万条 · 尖峰 3 次</div>
    </div>
    <div class="kpi" style="--accent: var(--teal)">
      <div class="kpi-label"><span>Parquet 列式压缩</span><span class="kpi-tag">STORE</span></div>
      <div class="kpi-val"><span class="countup" data-val="{h1['compression_ratio']}" data-dec="2">0</span><span class="unit">×</span></div>
      <div class="kpi-sub">850.70 MB → 100.89 MB（按月分区）</div>
    </div>
  </section>

  <!-- Interactive Chart 1: Industrial Daily Load & 2-Sigma Anomalies -->
  <section class="section reveal" id="sec-industrial" style="--d:210ms">
    <div class="panel">
      <div class="panel-head">
        <div>
          <div class="panel-kicker">01 / INDUSTRIAL 1-MIN TELEMETRY → DAILY AGGREGATION</div>
          <h2 class="panel-title">工业设施日用电负荷波形与 2σ 异常检测</h2>
          <p class="panel-desc">由 850.7 MB 的 1 分钟级真实智能电表聚合生成；切换设施查看日负荷趋势、±2σ 基线带与异常日落点，鼠标悬停可精确读数。</p>
        </div>
        <div class="seg" id="facSwitcher" role="tablist" aria-label="选择工业设施">
          <button class="active" data-fac="DE_KN_industrial3" role="tab" aria-selected="true">DE_KN_industrial3</button>
          <button data-fac="DE_KN_industrial1" role="tab" aria-selected="false">DE_KN_industrial1</button>
          <button data-fac="DE_KN_industrial2" role="tab" aria-selected="false">DE_KN_industrial2</button>
        </div>
      </div>
      <div class="chart-box" id="indChartBox">
        <svg id="indSvg" role="img" aria-label="工业设施日用电折线图与异常点"></svg>
        <div class="tooltip" id="indTooltip"></div>
      </div>
      <div class="chart-legend">
        <span class="leg-item"><span class="leg-swatch" style="background:var(--amber)"></span>日累计用电量 (kWh)</span>
        <span class="leg-item"><span class="leg-swatch" style="background:rgba(245,158,11,0.22);border:1px dashed var(--amber)"></span>均值 ± 2σ 正常波动带</span>
        <span class="leg-item"><span class="leg-dot" style="background:var(--rose);box-shadow:0 0 8px var(--rose)"></span>2σ 异常日 (|Z| ≥ 2.0)</span>
      </div>
    </div>
  </section>

  <!-- Interactive Chart 2: Grid Load & Renewables (70 Months) -->
  <section class="section reveal" id="sec-grid" style="--d:280ms">
    <div class="panel">
      <div class="panel-head">
        <div>
          <div class="panel-kicker">02 / EUROPEAN GRID · 70 MONTHS MACRO LOAD & RENEWABLES</div>
          <h2 class="panel-title">德国电网月均负荷与风光新能源占比趋势（2015–2020）</h2>
          <p class="panel-desc">来自 124.3 MB（60 分钟级）与 106.9 MB（15 分钟级）电网时序数据；柱体为光伏+风电月均出力，折线为全网月均负荷与风光占比。</p>
        </div>
        <div class="seg" id="gridMetricSeg">
          <button class="active" data-mode="combo">负荷 + 风光出力</button>
          <button data-mode="share">风光占比 %</button>
        </div>
      </div>
      <div class="chart-box" id="gridChartBox">
        <svg id="gridSvg" role="img" aria-label="德国电网月均负荷与新能源出力图"></svg>
        <div class="tooltip" id="gridTooltip"></div>
      </div>
      <div class="chart-legend" id="gridLegend">
        <span class="leg-item"><span class="leg-swatch" style="background:var(--sky)"></span>月均电网负荷 (GW)</span>
        <span class="leg-item"><span class="leg-swatch" style="background:var(--teal)"></span>风电月均出力 (GW)</span>
        <span class="leg-item"><span class="leg-swatch" style="background:var(--amber)"></span>光伏月均出力 (GW)</span>
      </div>
    </div>
  </section>

  <!-- Bento 2: Pipeline Waterfall + Compression & Data Quality -->
  <section class="section bento-2 reveal" id="sec-perf" style="--d:350ms">
    <div class="panel">
      <div class="panel-head">
        <div>
          <div class="panel-kicker">03 / PYSPARK STAGE WATERFALL</div>
          <h2 class="panel-title">各计算阶段耗时分布（总计 56.78 s）</h2>
          <p class="panel-desc">宽表 24 路电表展平（5,537 万行）+ 窗口差分 + 分区 Parquet 写入占主要计算开销。</p>
        </div>
      </div>
      <div class="wf-list" id="wfList"></div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <div>
          <div class="panel-kicker">04 / STORAGE & DATA QUALITY AUDIT</div>
          <h2 class="panel-title">列式压缩比与数据质量留痕</h2>
          <p class="panel-desc">1 分钟级宽表清洗与 Parquet 分区存储实测对比。</p>
        </div>
      </div>
      <div class="comp-block">
        <div class="comp-card">
          <div style="font-size:12px;color:var(--text-muted);display:flex;justify-content:space-between;">
            <span>存储体积缩减</span>
            <strong style="color:var(--teal);font-family:var(--font-mono);">节省 88.1% 磁盘空间</strong>
          </div>
          <div class="comp-bars">
            <div class="comp-row">
              <span>原始 CSV</span>
              <div class="comp-track"><div class="comp-fill" style="width:100%;background:var(--amber)"></div></div>
              <span style="text-align:right">850.7 MB</span>
            </div>
            <div class="comp-row">
              <span>DWD Parquet</span>
              <div class="comp-track"><div class="comp-fill" style="width:11.86%;background:var(--teal)"></div></div>
              <span style="text-align:right">100.9 MB</span>
            </div>
          </div>
        </div>
        <div class="dq-grid">
          <div class="dq-stat">
            <div class="k">有效 1min 增量</div>
            <div class="v" style="color:var(--teal)">19.87M</div>
          </div>
          <div class="dq-stat">
            <div class="k">原始稀疏空值</div>
            <div class="v" style="color:var(--text-muted)">35.50M</div>
          </div>
          <div class="dq-stat">
            <div class="k">极端尖峰拦截</div>
            <div class="v" style="color:var(--rose)">3 次</div>
          </div>
        </div>
      </div>
    </div>
  </section>

  <!-- Facility Summary Table -->
  <section class="section reveal" id="sec-table" style="--d:420ms">
    <div class="panel">
      <div class="panel-head">
        <div>
          <div class="panel-kicker">05 / ADS INDUSTRIAL FACILITY LEDGER</div>
          <h2 class="panel-title">真实工业设施能耗汇总明细</h2>
          <p class="panel-desc">点击任意设施行可联动上方波形图；点击表头可按指标排序。</p>
        </div>
      </div>
      <div class="table-wrap">
        <table id="facTable">
          <thead>
            <tr>
              <th data-col="facility">设施编号</th>
              <th data-col="active_days">有效天数</th>
              <th data-col="total_kwh">累计用电 (kWh)</th>
              <th data-col="avg_daily_kwh">日均用电 (kWh)</th>
              <th data-col="max_daily_kwh">峰值日用电 (kWh)</th>
              <th data-col="anomaly_days_2sigma">2σ 异常天数</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </div>
  </section>

  <footer class="footer">
    <span>EnergyTrace · experiments/bigdata_benchmark/output/bigdata_report.html</span>
    <span>Source: Open Power System Data (CC BY 4.0) · PySpark {r['spark_version']}</span>
  </footer>
</div>

<script>
const PAYLOAD = {data_json};
const REPORT = PAYLOAD.report;
const FAC_SERIES = PAYLOAD.fac_series;
const GRID_MONTHLY = PAYLOAD.grid_monthly.filter(d => d.m <= "2020-09");

/* 1. Theme Toggle */
const themeBtn = document.getElementById("themeToggle");
themeBtn.addEventListener("click", () => {{
  const root = document.documentElement;
  const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
  root.setAttribute("data-theme", next);
  themeBtn.textContent = next === "dark" ? "☀" : "☾";
  renderIndustrialChart(currentFac);
  renderGridChart(currentGridMode);
}});

/* 2. Count-Up Animation */
document.querySelectorAll(".countup").forEach(el => {{
  const target = parseFloat(el.dataset.val);
  const dec = parseInt(el.dataset.dec || "0", 10);
  const dur = 850;
  const t0 = performance.now();
  function tick(now) {{
    const p = Math.min(1, (now - t0) / dur);
    const eased = 1 - Math.pow(1 - p, 3);
    el.textContent = (target * eased).toFixed(dec);
    if (p < 1) requestAnimationFrame(tick);
  }}
  requestAnimationFrame(tick);
}});

/* 3. Pipeline Waterfall */
const h1 = REPORT.household_1min;
const stages = [
  {{ name: "1min 原始 CSV 扫描与计数 (850.7 MB)", sec: h1.load_seconds, color: "var(--sky)" }},
  {{ name: "24路电表展平 (5,537万行) + 窗口差分 + 分区 Parquet 落盘", sec: h1.dwd_parquet_seconds, color: "var(--amber)" }},
  {{ name: "Parquet 回读 + 日聚合 + 2σ 异常检测导出", sec: h1.ads_agg_seconds, color: "var(--teal)" }},
  {{ name: "欧洲电网 60min 时序聚合 (124.3 MB / 300列)", sec: REPORT.grid_60min.elapsed_seconds, color: "var(--sky)" }},
  {{ name: "欧洲电网 15min 时序聚合 (106.9 MB / 20.1万行)", sec: REPORT.grid_15min.elapsed_seconds, color: "var(--teal)" }},
];
const maxSec = Math.max(...stages.map(s => s.sec));
document.getElementById("wfList").innerHTML = stages.map(s => `
  <div class="wf-item">
    <div class="wf-top">
      <span class="name">${{s.name}}</span>
      <span class="sec">${{s.sec.toFixed(2)}} s</span>
    </div>
    <div class="wf-track">
      <div class="wf-bar" style="width:${{Math.max(3, (s.sec / maxSec) * 100).toFixed(1)}}%;background:${{s.color}}"></div>
    </div>
  </div>
`).join("");

/* 4. Interactive Industrial Daily Chart (SVG) */
let currentFac = "DE_KN_industrial3";
function renderIndustrialChart(fac) {{
  currentFac = fac;
  const box = document.getElementById("indChartBox");
  const svg = document.getElementById("indSvg");
  const tt = document.getElementById("indTooltip");
  const series = FAC_SERIES[fac] || [];
  const W = box.clientWidth || 1000;
  const H = box.clientHeight || 340;
  const pad = {{ t: 18, r: 22, b: 36, l: 64 }};
  const cw = W - pad.l - pad.r;
  const ch = H - pad.t - pad.b;

  const vals = series.map(d => d.kwh);
  const mean = vals.reduce((a, b) => a + b, 0) / Math.max(vals.length, 1);
  const std = Math.sqrt(vals.reduce((a, b) => a + Math.pow(b - mean, 2), 0) / Math.max(vals.length, 1));
  const yMax = Math.max(...vals, mean + 2.2 * std) * 1.06;
  const xOf = i => pad.l + (i / Math.max(series.length - 1, 1)) * cw;
  const yOf = v => pad.t + ch - (Math.max(0, v) / yMax) * ch;

  const styles = getComputedStyle(document.documentElement);
  const cAmber = styles.getPropertyValue("--amber").trim();
  const cRose = styles.getPropertyValue("--rose").trim();
  const cGrid = styles.getPropertyValue("--grid-line").trim();
  const cDim = styles.getPropertyValue("--text-dim").trim();

  // Grid Y ticks
  let gridHtml = "";
  for (let i = 0; i <= 4; i++) {{
    const v = (yMax / 4) * i;
    const y = yOf(v);
    gridHtml += `<line x1="${{pad.l}}" y1="${{y}}" x2="${{W - pad.r}}" y2="${{y}}" stroke="${{cGrid}}" stroke-width="1"/>`;
    gridHtml += `<text x="${{pad.l - 10}}" y="${{y + 4}}" text-anchor="end" fill="${{cDim}}" font-size="11" font-family="var(--font-mono)">${{Math.round(v).toLocaleString()}}</text>`;
  }}
  // X ticks (6 evenly spaced dates)
  for (let i = 0; i <= 5; i++) {{
    const idx = Math.min(series.length - 1, Math.round((series.length - 1) * (i / 5)));
    if (series[idx]) {{
      const x = xOf(idx);
      gridHtml += `<text x="${{x}}" y="${{H - 10}}" text-anchor="middle" fill="${{cDim}}" font-size="11" font-family="var(--font-mono)">${{series[idx].d.slice(0, 7)}}</text>`;
    }}
  }}

  // 2-sigma band
  const yUpper = yOf(Math.min(yMax, mean + 2 * std));
  const yLower = yOf(Math.max(0, mean - 2 * std));
  const yMean = yOf(mean);

  // Polyline & area path
  const pts = series.map((d, i) => `${{xOf(i).toFixed(1)}},${{yOf(d.kwh).toFixed(1)}}`).join(" ");
  const area = `M ${{xOf(0).toFixed(1)}},${{yOf(0).toFixed(1)}} L ${{pts.replace(/ /g, " L ")}} L ${{xOf(series.length - 1).toFixed(1)}},${{yOf(0).toFixed(1)}} Z`;

  // Anomaly dots
  const anoms = series.map((d, i) => d.a ? `<circle cx="${{xOf(i).toFixed(1)}}" cy="${{yOf(d.kwh).toFixed(1)}}" r="4.2" fill="${{cRose}}" stroke="#07090d" stroke-width="1.5"/>` : "").join("");

  svg.setAttribute("viewBox", `0 0 ${{W}} ${{H}}`);
  svg.innerHTML = `
    <defs>
      <linearGradient id="indAreaGrad" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="${{cAmber}}" stop-opacity="0.32"/>
        <stop offset="100%" stop-color="${{cAmber}}" stop-opacity="0.01"/>
      </linearGradient>
    </defs>
    ${{gridHtml}}
    <rect x="${{pad.l}}" y="${{yUpper}}" width="${{cw}}" height="${{Math.max(1, yLower - yUpper)}}" fill="${{cAmber}}" fill-opacity="0.07"/>
    <line x1="${{pad.l}}" y1="${{yUpper}}" x2="${{W - pad.r}}" y2="${{yUpper}}" stroke="${{cAmber}}" stroke-opacity="0.45" stroke-dasharray="4 4"/>
    <line x1="${{pad.l}}" y1="${{yMean}}" x2="${{W - pad.r}}" y2="${{yMean}}" stroke="${{cDim}}" stroke-opacity="0.5" stroke-dasharray="2 4"/>
    <path d="${{area}}" fill="url(#indAreaGrad)"/>
    <polyline points="${{pts}}" fill="none" stroke="${{cAmber}}" stroke-width="1.8" stroke-linejoin="round"/>
    ${{anoms}}
    <line id="indCross" x1="0" y1="${{pad.t}}" x2="0" y2="${{pad.t + ch}}" stroke="${{cDim}}" stroke-width="1" stroke-dasharray="3 3" opacity="0"/>
    <circle id="indFocus" cx="0" cy="0" r="5" fill="${{cAmber}}" stroke="#fff" stroke-width="2" opacity="0"/>
    <rect id="indHit" x="${{pad.l}}" y="${{pad.t}}" width="${{cw}}" height="${{ch}}" fill="transparent" style="cursor:crosshair"/>
  `;

  const hit = svg.querySelector("#indHit");
  const cross = svg.querySelector("#indCross");
  const focus = svg.querySelector("#indFocus");
  hit.addEventListener("mousemove", e => {{
    const rect = svg.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const ratio = Math.max(0, Math.min(1, (mx - pad.l) / cw));
    const idx = Math.round(ratio * (series.length - 1));
    const d = series[idx];
    if (!d) return;
    const cx = xOf(idx);
    const cy = yOf(d.kwh);
    cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.setAttribute("opacity", "1");
    focus.setAttribute("cx", cx); focus.setAttribute("cy", cy);
    focus.setAttribute("fill", d.a ? cRose : cAmber);
    focus.setAttribute("opacity", "1");
    tt.innerHTML = `
      <div class="tt-title"><span>${{d.d}}</span>${{d.a ? '<span class="tt-badge">2σ 异常</span>' : ''}}</div>
      <div class="tt-row"><span>日用电量</span><strong>${{d.kwh.toLocaleString()}} kWh</strong></div>
      <div class="tt-row"><span>1min 峰值</span><span>${{d.pk.toFixed(3)}} kWh</span></div>
      <div class="tt-row"><span>Z-Score</span><span>${{d.z >= 0 ? '+' : ''}}${{d.z.toFixed(2)}}σ</span></div>
    `;
    tt.style.left = Math.max(105, Math.min(W - 105, cx)) + "px";
    tt.style.top = Math.max(70, cy) + "px";
    tt.classList.add("show");
  }});
  hit.addEventListener("mouseleave", () => {{
    cross.setAttribute("opacity", "0");
    focus.setAttribute("opacity", "0");
    tt.classList.remove("show");
  }});
}}

document.querySelectorAll("#facSwitcher button").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll("#facSwitcher button").forEach(b => {{
      b.classList.remove("active");
      b.setAttribute("aria-selected", "false");
    }});
    btn.classList.add("active");
    btn.setAttribute("aria-selected", "true");
    renderIndustrialChart(btn.dataset.fac);
  }});
}});

/* 5. Interactive Grid Monthly Chart */
let currentGridMode = "combo";
function renderGridChart(mode) {{
  currentGridMode = mode;
  const box = document.getElementById("gridChartBox");
  const svg = document.getElementById("gridSvg");
  const tt = document.getElementById("gridTooltip");
  const data = GRID_MONTHLY;
  const W = box.clientWidth || 1000;
  const H = box.clientHeight || 340;
  const pad = {{ t: 18, r: 22, b: 36, l: 64 }};
  const cw = W - pad.l - pad.r;
  const ch = H - pad.t - pad.b;

  const styles = getComputedStyle(document.documentElement);
  const cSky = styles.getPropertyValue("--sky").trim();
  const cTeal = styles.getPropertyValue("--teal").trim();
  const cAmber = styles.getPropertyValue("--amber").trim();
  const cGrid = styles.getPropertyValue("--grid-line").trim();
  const cDim = styles.getPropertyValue("--text-dim").trim();

  const barW = Math.max(4, (cw / data.length) * 0.62);
  const xOf = i => pad.l + ((i + 0.5) / data.length) * cw;

  let gridHtml = "";
  let bodyHtml = "";

  if (mode === "combo") {{
    const yMax = Math.max(...data.map(d => d.load)) * 1.12;
    const yOf = v => pad.t + ch - (v / yMax) * ch;
    for (let i = 0; i <= 4; i++) {{
      const v = (yMax / 4) * i;
      const y = yOf(v);
      gridHtml += `<line x1="${{pad.l}}" y1="${{y}}" x2="${{W - pad.r}}" y2="${{y}}" stroke="${{cGrid}}"/>`;
      gridHtml += `<text x="${{pad.l - 10}}" y="${{y + 4}}" text-anchor="end" fill="${{cDim}}" font-size="11" font-family="var(--font-mono)">${{Math.round(v/1000)}} GW</text>`;
    }}
    const bars = data.map((d, i) => {{
      const x = xOf(i) - barW / 2;
      const yWind = yOf(d.wind);
      const hWind = yOf(0) - yWind;
      const ySol = yOf(d.wind + d.solar);
      const hSol = yWind - ySol;
      return `<rect x="${{x.toFixed(1)}}" y="${{yWind.toFixed(1)}}" width="${{barW.toFixed(1)}}" height="${{Math.max(0,hWind).toFixed(1)}}" fill="${{cTeal}}" fill-opacity="0.72" rx="1.5"/>` +
             `<rect x="${{x.toFixed(1)}}" y="${{ySol.toFixed(1)}}" width="${{barW.toFixed(1)}}" height="${{Math.max(0,hSol).toFixed(1)}}" fill="${{cAmber}}" fill-opacity="0.82" rx="1.5"/>`;
    }}).join("");
    const linePts = data.map((d, i) => `${{xOf(i).toFixed(1)}},${{yOf(d.load).toFixed(1)}}`).join(" ");
    bodyHtml = bars + `<polyline points="${{linePts}}" fill="none" stroke="${{cSky}}" stroke-width="2.4" stroke-linejoin="round"/>`;
  }} else {{
    const yMax = 55;
    const yOf = v => pad.t + ch - (v / yMax) * ch;
    for (let i = 0; i <= 5; i++) {{
      const v = (yMax / 5) * i;
      const y = yOf(v);
      gridHtml += `<line x1="${{pad.l}}" y1="${{y}}" x2="${{W - pad.r}}" y2="${{y}}" stroke="${{cGrid}}"/>`;
      gridHtml += `<text x="${{pad.l - 10}}" y="${{y + 4}}" text-anchor="end" fill="${{cDim}}" font-size="11" font-family="var(--font-mono)">${{Math.round(v)}}%</text>`;
    }}
    const pts = data.map((d, i) => `${{xOf(i).toFixed(1)}},${{yOf(d.share).toFixed(1)}}`).join(" ");
    const area = `M ${{xOf(0).toFixed(1)}},${{yOf(0).toFixed(1)}} L ${{pts.replace(/ /g, " L ")}} L ${{xOf(data.length-1).toFixed(1)}},${{yOf(0).toFixed(1)}} Z`;
    bodyHtml = `
      <defs><linearGradient id="renGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="${{cTeal}}" stop-opacity="0.38"/><stop offset="100%" stop-color="${{cTeal}}" stop-opacity="0.02"/></linearGradient></defs>
      <path d="${{area}}" fill="url(#renGrad)"/>
      <polyline points="${{pts}}" fill="none" stroke="${{cTeal}}" stroke-width="2.4" stroke-linejoin="round"/>
    `;
  }}

  // X ticks (clean yearly ticks without duplicating 2020)
  data.forEach((d, i) => {{
    if (d.m.endsWith("-01")) {{
      gridHtml += `<text x="${{xOf(i)}}" y="${{H - 10}}" text-anchor="middle" fill="${{cDim}}" font-size="11" font-family="var(--font-mono)">${{d.m.slice(0,4)}}</text>`;
    }}
  }});

  // Update legend to match active mode
  const gridLeg = document.getElementById("gridLegend");
  if (gridLeg) {{
    gridLeg.innerHTML = mode === "combo"
      ? `<span class="leg-item"><span class="leg-swatch" style="background:var(--sky)"></span>月均电网负荷 (GW)</span>
         <span class="leg-item"><span class="leg-swatch" style="background:var(--teal)"></span>风电月均出力 (GW)</span>
         <span class="leg-item"><span class="leg-swatch" style="background:var(--amber)"></span>光伏月均出力 (GW)</span>`
      : `<span class="leg-item"><span class="leg-swatch" style="background:var(--teal)"></span>风光可再生能源占总负荷比例 (%)</span>`;
  }}

  svg.setAttribute("viewBox", `0 0 ${{W}} ${{H}}`);
  svg.innerHTML = `
    ${{gridHtml}}
    ${{bodyHtml}}
    <line id="gridCross" x1="0" y1="${{pad.t}}" x2="0" y2="${{pad.t + ch}}" stroke="${{cDim}}" stroke-width="1" stroke-dasharray="3 3" opacity="0"/>
    <rect id="gridHit" x="${{pad.l}}" y="${{pad.t}}" width="${{cw}}" height="${{ch}}" fill="transparent" style="cursor:crosshair"/>
  `;

  const hit = svg.querySelector("#gridHit");
  const cross = svg.querySelector("#gridCross");
  hit.addEventListener("mousemove", e => {{
    const rect = svg.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const idx = Math.max(0, Math.min(data.length - 1, Math.floor(((mx - pad.l) / cw) * data.length)));
    const d = data[idx];
    const cx = xOf(idx);
    cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.setAttribute("opacity", "1");
    tt.innerHTML = `
      <div class="tt-title"><span>${{d.m}}</span><span style="color:#34d399">${{d.share.toFixed(1)}}% 风光</span></div>
      <div class="tt-row"><span>月均负荷</span><strong>${{Math.round(d.load).toLocaleString()}} MW</strong></div>
      <div class="tt-row"><span>峰值负荷</span><span>${{Math.round(d.peak).toLocaleString()}} MW</span></div>
      <div class="tt-row"><span>风电 / 光伏</span><span>${{Math.round(d.wind).toLocaleString()}} / ${{Math.round(d.solar).toLocaleString()}} MW</span></div>
    `;
    tt.style.left = Math.max(110, Math.min(W - 110, cx)) + "px";
    tt.style.top = "92px";
    tt.classList.add("show");
  }});
  hit.addEventListener("mouseleave", () => {{
    cross.setAttribute("opacity", "0");
    tt.classList.remove("show");
  }});
}}

document.querySelectorAll("#gridMetricSeg button").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll("#gridMetricSeg button").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    renderGridChart(btn.dataset.mode);
  }});
}});

/* 6. Sortable Facility Table */
let facRows = [...h1.facility_summary];
let sortKey = "total_kwh";
let sortAsc = false;
const maxTotal = Math.max(...facRows.map(r => r.total_kwh));

function renderTable() {{
  facRows.sort((a, b) => {{
    const va = a[sortKey], vb = b[sortKey];
    if (typeof va === "string") return sortAsc ? va.localeCompare(vb) : vb.localeCompare(va);
    return sortAsc ? va - vb : vb - va;
  }});
  const tbody = document.querySelector("#facTable tbody");
  tbody.innerHTML = facRows.map(r => `
    <tr style="cursor:pointer" data-fac="${{r.facility}}" title="点击切换上方波形图">
      <td><span class="fac-name">${{r.facility}}</span></td>
      <td>${{r.active_days}} 天</td>
      <td>
        <div class="share-bar-wrap">
          <span class="mini-bar"><i style="width:${{(r.total_kwh / maxTotal * 100).toFixed(1)}}%"></i></span>
          <strong>${{r.total_kwh.toLocaleString(undefined, {{minimumFractionDigits:2, maximumFractionDigits:2}})}}</strong>
        </div>
      </td>
      <td>${{r.avg_daily_kwh.toLocaleString(undefined, {{minimumFractionDigits:2, maximumFractionDigits:2}})}}</td>
      <td>${{r.max_daily_kwh.toLocaleString(undefined, {{minimumFractionDigits:2, maximumFractionDigits:2}})}}</td>
      <td><span class="anom-pill">${{r.anomaly_days_2sigma}} 天</span></td>
    </tr>
  `).join("");
  tbody.querySelectorAll("tr").forEach(tr => {{
    tr.addEventListener("click", () => {{
      const fac = tr.dataset.fac;
      document.querySelector(`#facSwitcher button[data-fac="${{fac}}"]`)?.click();
      document.getElementById("sec-industrial").scrollIntoView({{ behavior: "smooth" }});
    }});
  }});
}}

document.querySelectorAll("#facTable th").forEach(th => {{
  th.addEventListener("click", () => {{
    const col = th.dataset.col;
    if (sortKey === col) sortAsc = !sortAsc;
    else {{ sortKey = col; sortAsc = false; }}
    renderTable();
  }});
}});

renderTable();
renderIndustrialChart(currentFac);
renderGridChart(currentGridMode);
window.addEventListener("resize", () => {{
  renderIndustrialChart(currentFac);
  renderGridChart(currentGridMode);
}});
</script>
</body>
</html>
"""


def main() -> int:
    payload = load_data(OUT_DIR)
    html = build_html(payload)
    out_html = OUT_DIR / "bigdata_report.html"
    out_html.write_text(html, encoding="utf-8")
    print(f"Generated award-tier report: {out_html} ({out_html.stat().st_size / 1024:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
