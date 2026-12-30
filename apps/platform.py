"""Run the modular monolith locally with python -m apps.platform [--demo]."""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from apps.api.routers.decisions import router
from apps.api.routers.equipment_schedule import router as equipment_schedule
from apps.api.routers.opsd_tasks import router as meter_tasks
from apps.decisions import is_demo
from apps.api.app import app as legacy, entry_page as application_entry_page

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "apps" / "web" / "decision_ui"
app = FastAPI(
    title="能迹 EnergyTrace——工业能源智能决策平台",
    version="2.0.0", docs_url="/decisions/docs", openapi_url="/decisions/openapi.json",
    redoc_url=None, swagger_ui_oauth2_redirect_url=None,
)
app.include_router(router)
app.include_router(meter_tasks)
app.include_router(equipment_schedule)


@app.get("/applications", include_in_schema=False)
def applications(request: Request):
    port = str(request.url.port) if request.url.port else "8020"
    return HTMLResponse(application_entry_page(port=port, platform_mode=True),
                        headers={"Cache-Control": "no-store"})


@app.get("/", include_in_schema=False)
def landing():
    return RedirectResponse("/decisions")


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    fields = [".".join(map(str, error["loc"][1:])) for error in exc.errors()]
    return JSONResponse({"detail": "请检查输入字段 " + "、".join(fields)}, status_code=422)


@app.get("/decisions", include_in_schema=False)
def workspace():
    page = (UI / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(page.replace("__PLANT__", "模拟工厂" if is_demo() else "本地工厂"), headers={
        "Cache-Control": "no-store", "Referrer-Policy": "same-origin",
        "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self'",
    })


@app.get("/decisions/{asset}", include_in_schema=False)
def asset(asset: str):
    types = {"equipment_schedule.js": "text/javascript", "equipment_schedule.css": "text/css",
             "workspace.css": "text/css", "workspace.js": "text/javascript",
             "evidence.js": "text/javascript", "mark.svg": "image/svg+xml",
             "boot.js": "text/javascript", "locale.js": "text/javascript", "electricity.js": "text/javascript",
             "priority.js": "text/javascript", "priority_view.js": "text/javascript", "priority.css": "text/css",
             "shift.js": "text/javascript", "shift_view.js": "text/javascript", "period_view.js": "text/javascript", "shift.css": "text/css",
             "model_review.js": "text/javascript",
             "opsd_tasks.js": "text/javascript", "task_view.js": "text/javascript",
             "window_view.js": "text/javascript", "portfolio_view.js": "text/javascript",
             "portfolio_opt_view.js": "text/javascript", "portfolio_plan_view.js": "text/javascript",
             "opsd_tasks.css": "text/css",
             "curves.js": "text/javascript", "electricity.css": "text/css"}
    if asset not in types:
        return JSONResponse({"detail": "资源不存在"}, 404)
    return FileResponse(UI / asset, media_type=types[asset], headers={"Cache-Control": "no-cache"})


# The legacy root mount would otherwise turn method mismatches into 404 responses.
@app.api_route("/api/v2/decisions/opsd/{site}", methods=["POST", "PUT", "PATCH", "DELETE"],
               include_in_schema=False)
def readonly_meter():
    return JSONResponse({"detail": "公开电表仅支持读取 / Read-only meter data"},
                        status_code=405, headers={"Allow": "GET"})


# Explicit routes take precedence. Mounting does not mutate the v1 route table or schema.
app.mount("/", legacy)


def _ensure_demo_report(target: Path, input_dir: Path | None = None) -> Path:
    """Build once per demo start, without sharing CLI globals or serving a partial file."""
    import subprocess
    import sys
    import tempfile

    src_dir = (input_dir or ROOT / "tests/baseline").resolve()
    target = target.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix="demo-") as directory:
        output = Path(directory) / "report.html"
        subprocess.run(
            [sys.executable, "-m", "apps.report.cli", "--input-dir", str(src_dir), "--output", str(output)],
            cwd=ROOT, env={**os.environ, "ENERGY_DATA_BACKEND": "csv", "ENERGY_OUTPUT_DIR": str(src_dir)},
            check=True,
        )
        output.replace(target)
    return target


def main():
    import uvicorn
    parser = argparse.ArgumentParser(description=app.title)
    parser.add_argument("--port", type=int, default=8020)
    parser.add_argument("--demo", action="store_true", help="使用 tests/baseline 模拟快照，隔离演示任务")
    parser.add_argument("--open", action="store_true", help="服务就绪后在默认浏览器中打开决策工作台")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口应在 1 到 65535 之间")
    if args.demo:
        os.environ["ENERGY_DATA_BACKEND"] = "csv"
        os.environ["ENERGY_OUTPUT_DIR"] = str(ROOT / "tests/baseline")
        os.environ["ENERGY_DIAGNOSTICS_DB"] = str(ROOT / "var/demo-feedback.sqlite3")
        os.environ["ENERGY_DECISIONS_DB"] = str(ROOT / "var/demo-decisions.sqlite3")
        os.environ["LLM_API_URL"] = os.environ["LLM_MODEL"] = ""
        os.environ["ENERGY_REPORT_HTML"] = str(_ensure_demo_report(ROOT / "var/demo-report.html"))
    url = f"http://127.0.0.1:{args.port}/decisions"
    print(f"{app.title}   {url}", flush=True)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port))
    if args.open:
        import threading
        import time
        import webbrowser

        def launch():
            for _ in range(100):
                if server.started:
                    webbrowser.open(url)
                    return
                time.sleep(0.1)

        threading.Thread(target=launch, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
