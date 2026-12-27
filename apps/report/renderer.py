"""Render a self-contained HTML report from an already assembled payload."""
import json
from html import escape
from pathlib import Path
from urllib.parse import quote

from apps.report.compatibility import LEGACY, bind_period_labels, period_context, report_context

SOURCES = Path(__file__).resolve().parents[2] / "apps" / "web"
DEFAULT_TEMPLATE = str(SOURCES / "report_template.html")


def _public_facts(html, source):
    """Bind source attribution in the file itself, including clients without JS."""
    marker = '<ul class="facts">'
    start = html.index(marker) + len(marker)
    end = html.index('</ul>', start)
    doi = source["doi"]
    policy = {"auto": " · 逐周自动选模", "baseline": " · 四周中位数"}.get(source["forecast"], "")
    label = "研究输入" if source["data_kind"] == "research_input" else "公开实测"
    facts = (
        f'<li>{label} <b>{escape(source["name"])}</b>（{escape(source["title"])}）</li>'
        f'<li>数据来源 <a href="https://doi.org/{quote(doi)}" target="_blank" rel="noopener">'
        f'DOI {escape(doi)} ↗</a></li>'
        f'<li>全期异常 <b>{int(source["anomalies"])} 条</b>{policy}</li>'
        f'<li>统计口径 <b>{escape(source["note"])}</b></li>'
    )
    return html[:start] + facts + html[end:]


def render(data, *, template=DEFAULT_TEMPLATE):
    with open(template, encoding="utf-8") as fh:
        html = fh.read()

    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "\\u003c/")
    if data.get("source_info"):
        html = _public_facts(html, data["source_info"])

    # 占位符是一段区间: /*__DATA__*/ ... /*__END__*/
    # 模板里该区间内是 null, 所以模板单独打开也是合法 JS(不会因语法错误整页脚本失效);
    # 生成时把整段区间换成 JSON。只替换第一个区间, 避免误伤正文里出现的同样字样。
    start, end = "/*__DATA__*/", "/*__END__*/"
    i = html.find(start)
    j = html.find(end, i + len(start)) if i != -1 else -1
    if i == -1 or j == -1:
        raise SystemExit(f"[错误] 模板 {template} 缺少 {start} ... {end} 占位区间")
    context = report_context(data)
    p_ctx = period_context(context)
    from governance.semantic.browser import contract
    semantic_contract = contract() if p_ctx == LEGACY else contract(context=p_ctx)
    semantic = json.dumps(semantic_contract, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c')
    engine = (SOURCES / 'semantic_metrics.js').read_text(encoding='utf-8')
    marker = '/*__SEMANTIC_ENGINE__*/'
    if html.count(marker) != 1:
        raise ValueError('Semantic engine placeholder missing or duplicated')
    html = html.replace(marker, 'window.ENERGY_SEMANTIC_CONTRACT = ' + semantic + ';\n' + engine)
    from governance.contracts.analysis_report import integrate
    html = bind_period_labels(integrate(html, context=p_ctx), context)
    # Local and Pages artifacts embed the same layout and 3D scene, without a CDN.
    styles = '\n'.join((SOURCES / filename).read_text(encoding='utf-8')
                       for filename in ('report_layout.css', 'energy_scene.css'))
    scripts = '\n'.join((SOURCES / filename).read_text(encoding='utf-8')
                        for filename in ('report_layout.js', 'energy_scene.js'))
    for placeholder, replacement in (
        ('<!--__REPORT_LAYOUT_STYLES__-->', '<style>\n' + styles + '\n</style>'),
        ('</body>', '<script>\n' + scripts + '\n</script>\n</body>'),
    ):
        if html.count(placeholder) != 1:
            raise ValueError('Report experience placeholder missing or duplicated')
        html = html.replace(placeholder, replacement)
    i = html.index(start) + len(start)
    return html[:i] + payload + html[html.index(end, i) + len(end):]
