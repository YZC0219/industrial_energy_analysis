"""Run the modular monolith locally with python -m apps.platform [--demo]."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import time
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from apps.api.routers.auth import router as auth_router
from apps.api.routers.decisions import router
from apps.api.routers.enterprise_data import router as enterprise_data_router
from apps.api.routers.equipment_schedule import router as equipment_schedule
from apps.api.routers.ops import normalize_path_group, record_http_request, router as ops_router
from apps.api.routers.opsd_tasks import router as meter_tasks
from apps.api.routers.portfolio_uncertainty import router as portfolio_uncertainty_router
from apps.decisions import is_demo
from apps.api.app import app as legacy, entry_page as application_entry_page

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "apps" / "web" / "decision_ui"
STUDIO_DIST = ROOT / "apps" / "web" / "portfolio-studio" / "dist"
_REQUEST_ID_RE = re.compile(r"\A[A-Za-z0-9._-]{1,64}\Z", re.ASCII)
_STATIC_META_PATHS = frozenset({
    "/openapi.json",
    "/decisions/openapi.json",
    "/docs",
    "/decisions/docs",
    "/docs/oauth2-redirect",
    "/redoc",
})


def _resolve_request_id(scope: Scope) -> str:
    raw_headers = scope.get("headers") or ()
    matches = [value for key, value in raw_headers if key.lower() == b"x-request-id"]
    if len(matches) == 1:
        candidate = matches[0].decode("latin-1")
        if _REQUEST_ID_RE.fullmatch(candidate):
            return candidate
    return uuid4().hex[:16]


def _resolve_path_group(scope: Scope, raw_path: str, status_code: int) -> str:
    route = scope.get("route")
    route_path = getattr(route, "path", None)
    if isinstance(route_path, str) and route_path and not hasattr(route, "routes"):
        return normalize_path_group(route_path)
    if raw_path in _STATIC_META_PATHS:
        return raw_path
    if status_code == 404:
        return "/unmatched"
    return normalize_path_group(raw_path)


class ObservabilityMiddleware:
    """Lightweight pure-ASGI middleware for Request-ID, latency headers, and metrics."""

    def __init__(self, asgi_app: ASGIApp) -> None:
        self.app = asgi_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request_id = _resolve_request_id(scope)
        state = scope.setdefault("state", {})
        if isinstance(state, dict):
            state["request_id"] = request_id

        method = str(scope.get("method") or "GET")
        raw_path = str(scope.get("path") or "/")
        start = time.perf_counter()
        recorded = False

        async def send_wrapper(message: Message) -> None:
            nonlocal recorded
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                elapsed_ms = max(0.0, (time.perf_counter() - start) * 1000.0)
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Response-Time-Ms"] = f"{elapsed_ms:.2f}"
                if not recorded:
                    recorded = True
                    record_http_request(
                        method,
                        _resolve_path_group(scope, raw_path, status_code),
                        status_code,
                        elapsed_ms,
                    )
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            if not recorded:
                recorded = True
                elapsed_ms = max(0.0, (time.perf_counter() - start) * 1000.0)
                record_http_request(
                    method,
                    _resolve_path_group(scope, raw_path, 500),
                    500,
                    elapsed_ms,
                )
            raise


app = FastAPI(
    title="能迹 EnergyTrace——工业能源智能决策平台",
    version="2.0.0", docs_url="/decisions/docs", openapi_url="/decisions/openapi.json",
    redoc_url=None, swagger_ui_oauth2_redirect_url=None,
)
app.add_middleware(ObservabilityMiddleware)
app.include_router(router)
app.include_router(meter_tasks)
app.include_router(portfolio_uncertainty_router)
app.include_router(enterprise_data_router)
app.include_router(equipment_schedule)
app.include_router(auth_router)
app.include_router(ops_router)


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
             "portfolio_replan.js": "text/javascript", "portfolio_replan_view.js": "text/javascript",
             "portfolio_replan.css": "text/css", "opsd_tasks.css": "text/css",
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


# Serve built React + TypeScript Portfolio Studio at /studio (leaves /decisions and v1 untouched).
_STUDIO_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".json": "application/json; charset=utf-8",
}


def _studio_file(rel_path: str):
    if not STUDIO_DIST.is_dir():
        return JSONResponse(
            {"detail": "React Studio 前端尚未构建，请先在 apps/web/portfolio-studio 运行 npm run build"},
            status_code=503,
        )
    dist_real = STUDIO_DIST.resolve()
    target = (dist_real / rel_path).resolve()
    try:
        target.relative_to(dist_real)
    except ValueError:
        return JSONResponse({"detail": "资源不存在"}, 404)
    if not target.is_file():
        return JSONResponse({"detail": "资源不存在"}, 404)
    media = _STUDIO_MIME.get(target.suffix.lower())
    if not media:
        return JSONResponse({"detail": "资源不存在"}, 404)
    cache = "public, max-age=31536000, immutable" if rel_path.startswith("assets/") else "no-cache"
    return FileResponse(target, media_type=media, headers={
        "Cache-Control": cache,
        "Referrer-Policy": "same-origin",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'",
    })


@app.get("/studio", include_in_schema=False)
def studio_redirect():
    return RedirectResponse("/studio/")


@app.get("/studio/", include_in_schema=False)
def studio_index():
    return _studio_file("index.html")


@app.get("/studio/{asset_path:path}", include_in_schema=False)
def studio_asset(asset_path: str):
    if ".." in asset_path or "\\" in asset_path or not asset_path:
        return JSONResponse({"detail": "资源不存在"}, 404)
    return _studio_file(asset_path)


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
        os.environ["ENERGY_ENTERPRISE_DB"] = str(ROOT / "var/demo-enterprise.sqlite3")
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
