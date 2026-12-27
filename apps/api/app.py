"""Analytics facade and diagnostic feedback over reproducible outputs."""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from apps.api.dependencies import ROOT, business_date, generated_at, number, output_dir, read_csv
from apps.api.routers import (
    anomalies as anomaly_routes,
    assets as asset_routes,
    metrics as metric_routes,
    plants as plant_routes,
    reports,
    semantic,
)

# Preserve the existing Python handler imports alongside apps.api.app:app.
from apps.api.routers.anomalies import anomalies
from apps.api.routers.metrics import metrics
from apps.api.routers.plants import get_plant_ranking
from apps.api.routers.reports import report_page, report_summary
from apps.api.routers.semantic import (
    get_semantic_catalog,
    get_semantic_definition,
    get_semantic_definitions,
    get_semantic_metric,
    get_semantic_query,
)

app = FastAPI(
    title="Industrial Energy Analysis API",
    version="1.0.0",
    description=(
        "指标、异常与摘要按部署配置读取 MySQL 或分析快照；"
        "诊断反馈单独存储，业务指标接口不修改 MySQL/Hive；多格式文档接口独立读写 MySQL。"
    ),
)

from governance.semantic.mysql_source import enabled as mysql_enabled
from apps.diagnostics.service import model_status
from apps.diagnostics.service import router as diagnostics_router
app.include_router(diagnostics_router)
from apps.diagnostics.pipeline_dashboard import router as pipeline_router
app.include_router(pipeline_router)
app.include_router(semantic.router)


@app.get("/health", tags=["运行状态"])
def health() -> dict[str, Any]:
    from governance.semantic.mysql_source import enabled
    if enabled():
        try:
            read_csv("Q01_能源消费总览.csv")
        except HTTPException:
            return {"status": "degraded", "data_source": "mysql"}
        return {"status": "ok", "data_source": "mysql", "missing_artifacts": []}
    required = ["Q01_能源消费总览.csv", "Q02_剔除公用工程后的能耗总览.csv",
                "Q03_各车间综合能耗排名.csv",
                "Q16_单耗异常日检测_2sigma.csv", "Q22_能耗突增预警_环比超25pct.csv",
                "Q28_各车间日度能耗与产量.csv"]
    missing = [name for name in required if not (output_dir() / name).is_file()]
    return {"status": "degraded" if missing else "ok", "missing_artifacts": missing}


app.include_router(metric_routes.router)
app.include_router(anomaly_routes.router)
app.include_router(reports.router)


ENTRY_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>能迹 · 可视化入口</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Noto+Sans+SC:wght@400;500;700&family=Space+Grotesk:wght@500;600&display=swap">
<style>
/* 设计基调: 工业仪表盘的纸面感 — 暖白底、墨绿主色、细网格、等宽数字 */
:root{
  --bg:#f6f7f4; --surface:#ffffff; --surface-2:#eef1ec;
  --ink:#16261f; --ink-2:#5a6b62; --line:#dde4dd; --line-strong:#c3cfc5;
  --accent:#1f5e46; --accent-soft:#e3efe8; --warm:#b8763a;
  --r:14px;
  --font-body:"Noto Sans SC",ui-sans-serif,system-ui,"Microsoft YaHei",sans-serif;
  --font-display:"Space Grotesk","Noto Sans SC",ui-sans-serif,system-ui,sans-serif;
  color-scheme:light;
}
@media (prefers-color-scheme:dark){
  :root{--bg:#0f1714; --surface:#17211d; --surface-2:#1d2a25;
    --ink:#e8efe9; --ink-2:#96a89e; --line:#27352f; --line-strong:#3a4c44;
    --accent:#79cfa9; --accent-soft:#1b3229; --warm:#d69a68; color-scheme:dark}
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.65 var(--font-body);
  background-image:linear-gradient(var(--line) 1px,transparent 1px),linear-gradient(90deg,var(--line) 1px,transparent 1px);
  background-size:44px 44px;background-position:-1px -1px}
body::before{content:"";position:fixed;inset:0;background:radial-gradient(120% 70% at 50% 0%,transparent 40%,var(--bg) 100%);pointer-events:none}
main{position:relative;max-width:1120px;margin:auto;padding:64px 28px 48px}
.eyebrow{display:flex;align-items:center;gap:10px;font:500 11px/1 var(--font-display);letter-spacing:.22em;
  text-transform:uppercase;color:var(--ink-2);margin:0 0 18px}
.eyebrow i{width:22px;height:1px;background:var(--line-strong);display:inline-block}
h1{font:600 clamp(30px,4.4vw,46px)/1.15 var(--font-display);margin:0 0 12px;letter-spacing:-.02em;text-wrap:balance}
.lede{color:var(--ink-2);margin:0;max-width:54ch;font-size:15px}
.meta{display:flex;flex-wrap:wrap;gap:0;margin:28px 0 34px;border:1px solid var(--line);border-radius:10px;
  background:var(--surface);overflow:hidden}
.meta div{flex:1 1 150px;padding:12px 18px;border-right:1px solid var(--line)}
.meta div:last-child{border-right:0}
.meta dt{font-size:11px;color:var(--ink-2);letter-spacing:.06em;margin:0 0 3px}
.meta dd{margin:0;font:600 14px/1.4 var(--font-display);font-variant-numeric:tabular-nums}
.meta dd.ok{color:var(--accent)}
.meta dd.warn{color:var(--warm)}

.primary{display:grid;grid-template-columns:minmax(0,1fr);gap:0;border:1px solid var(--line-strong);
  border-radius:var(--r);background:var(--surface);overflow:hidden;box-shadow:0 1px 0 var(--line),0 18px 40px -32px #16261f55}
.primary-head{display:flex;align-items:baseline;gap:14px;padding:22px 26px 0}
h2{font:600 19px/1.3 var(--font-display);margin:0;letter-spacing:-.01em}
.primary-head p{margin:0;font-size:13px;color:var(--ink-2)}
.views{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));padding:22px 18px 18px;gap:12px}
a.view{position:relative;display:flex;flex-direction:column;gap:6px;padding:18px 18px 16px;border-radius:10px;
  border:1px solid var(--line);background:var(--surface-2);color:inherit;text-decoration:none;
  min-width:0;transition:border-color .18s,background .18s}
a.view:hover,a.view:focus-visible{border-color:var(--accent);background:var(--accent-soft);outline:none}
a.view b{font-size:16px;font-weight:600;display:flex;align-items:center;gap:8px}
a.view b::after{content:"↗";font-size:12px;color:var(--ink-2);opacity:0;transition:opacity .15s}
a.view:hover b::after,a.view:focus-visible b::after{opacity:1}
a.view span{font-size:12.5px;color:var(--ink-2);line-height:1.55}
a.view small{font:500 10px/1 var(--font-display);letter-spacing:.14em;color:var(--accent);margin-top:auto;padding-top:8px}

.secondary{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;margin-top:14px}
a.tile{display:flex;flex-direction:column;gap:8px;padding:18px 20px;border:1px solid var(--line);border-radius:12px;
  background:var(--surface);color:inherit;text-decoration:none;min-width:0;transition:border-color .18s,transform .18s}
a.tile:hover,a.tile:focus-visible{border-color:var(--accent);transform:translateY(-2px);outline:none}
a.tile h3{font:600 15px/1.35 var(--font-display);margin:0;display:flex;align-items:center;justify-content:space-between;gap:8px}
a.tile h3::after{content:"↗";font-size:12px;color:var(--ink-2)}
a.tile p{margin:0;font-size:12.5px;color:var(--ink-2);line-height:1.55}
a.tile .tag{align-self:flex-start;font:500 10px/1 var(--font-display);letter-spacing:.12em;text-transform:uppercase;
  color:var(--ink-2);border:1px solid var(--line);border-radius:999px;padding:4px 8px}

footer{display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap;margin-top:38px;padding-top:18px;
  border-top:1px solid var(--line);font-size:12px;color:var(--ink-2)}
footer code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:11.5px;color:var(--ink)}
@media (max-width:820px){
  main{padding:44px 20px 36px}
  .views,.secondary{grid-template-columns:minmax(0,1fr)}
  .meta div{flex:1 1 100%;border-right:0;border-bottom:1px solid var(--line)}
  .meta div:last-child{border-bottom:0}
  .primary-head{flex-direction:column;gap:6px}
}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
</style></head><body><main>
<p class="eyebrow"><i></i>EnergyTrace / 可视化</p>
<h1>能迹 · 可视化入口</h1>
<p class="lede">一个本机服务承载全部视图。能耗分析页内含报告、数据大屏、操作台三块，顶栏随时切换，共用同一份分析产物。</p>
<dl class="meta">
  <div><dt>数据源</dt><dd>__DATA_SOURCE__</dd></div>
  <div><dt>报告产物</dt><dd class="__REPORT_CLASS__">__REPORT_STATE__</dd></div>
  <div><dt>诊断模型</dt><dd>__MODEL_STATE__</dd></div>
  <div><dt>本机端口</dt><dd>__PORT__</dd></div>
</dl>

<section class="primary" aria-labelledby="g-main">
  <div class="primary-head">
    <h2 id="g-main">能耗分析</h2>
    <p>从全厂概览进入报告、诊断和多厂对比</p>
  </div>
  <div class="views">
    <a class="view" href="/report"><b>报告</b><span>能源总览、车间排名、冷暖与产能关联；正文数字逐条标注口径。</span><small>01 / REPORT</small></a>
    <a class="view" href="/report?view=dash"><b>数据大屏</b><span>按车间、能源品种、日期区间联动的驾驶舱视图。</span><small>02 / DASHBOARD</small></a>
    <a class="view" href="/report?view=ops"><b>操作台</b><span>异常清单、证据详情、受控问答与处置反馈，每次判断留痕。</span><small>03 / CONSOLE</small></a>
    <a class="view" href="/opsd/"><b>多厂工作台</b><span>切换模拟工厂、德国电表、韩国钢厂、爱尔兰制造厂和蒸汽研究数据，核查异常并查看报告。</span><small>04 / REAL SITES</small></a>
  </div>
</section>

__PLATFORM_SECTION__

<div class="secondary">
  <a class="tile" href="/pipeline"><span class="tag">运行</span><h3>运行看板</h3><p>最近一次数据管道批次、各环节是否跟上、环境检查与启动延迟。</p></a>
  <a class="tile" href="/data-explorer"><span class="tag">数据</span><h3>数据探索</h3><p>导入 JSON / XML / CSV，自动识别字段并生成图表，可存回 MySQL。</p></a>
  <a class="tile" href="/docs"><span class="tag">接口 v1</span><h3>基础接口文档</h3><p>查看指标、资产、工厂排名、报告摘要和诊断接口。</p></a>
</div>

<footer>
  <span>入口由 <code>start_viz.cmd</code> 启动；关闭命令窗口即停止服务。</span>
  <span>GitHub Pages 只托管静态报告，问答与反馈需要本机服务。</span>
</footer>
</main></body></html>
"""


PLATFORM_SECTION_HTML = """
<section class="primary" style="margin-top:14px" aria-labelledby="g-platform">
  <div class="primary-head">
    <h2 id="g-platform">决策与 v2.0 接口</h2>
    <p>查看预警、试算移峰费用，再把处理结果记入任务。</p>
  </div>
  <div class="views">
    <a class="view" href="/decisions"><b>智能决策工作台</b><span>异常处置闭环、节能情景推演、整改派单与 OPSD 逐周四模型回测。</span><small>05 / DECISIONS</small></a>
    <a class="view" href="/decisions/docs"><b>决策接口文档 v2.0</b><span>查询预警、试算排程、跟踪整改任务和回放公开电表。</span><small>06 / API V2</small></a>
  </div>
</section>
"""


@app.get("/", include_in_schema=False)
def index(request: Request):
    from fastapi.responses import HTMLResponse
    port = str(request.url.port) if request.url.port else "8010"
    return HTMLResponse(entry_page(port=port, platform_mode=False), headers={"Cache-Control": "no-store"})


def entry_page(*, port: str = "8010", platform_mode: bool = False):
    from apps.api.routers.reports import report_html_path
    data_source = "MySQL" if mysql_enabled() else "分析快照 CSV"
    has_report = report_html_path() is not None
    model_state = "离线规则" if model_status()["state"] == "offline" else "在线模型"
    return (ENTRY_PAGE.replace("__DATA_SOURCE__", data_source)
            .replace("__REPORT_STATE__", "已生成" if has_report else "缺失")
            .replace("__REPORT_CLASS__", "ok" if has_report else "warn")
            .replace("__MODEL_STATE__", model_state)
            .replace("__PORT__", port)
            .replace("__PLATFORM_SECTION__", PLATFORM_SECTION_HTML if platform_mode else ""))


@app.get("/data-explorer", include_in_schema=False)
def data_explorer():
    from fastapi.responses import FileResponse
    return FileResponse(ROOT / "apps" / "web" / "data_explorer.html")


from apps.api.routers import plant_workspace
app.include_router(plant_workspace.router)

app.include_router(reports.page_router)

from apps.diagnostics.document_store import router as document_router
app.include_router(document_router)

# Phase 2 routers appended after all 15 Phase 1 OpenAPI operations so legacy operationId order is preserved.
app.include_router(semantic.definitions_router)
app.include_router(asset_routes.router)
app.include_router(plant_routes.router)
