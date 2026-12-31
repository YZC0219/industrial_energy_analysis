"""Playwright production-build acceptance for Agent Workbench (React 19 + TS + Tailwind + SSE + CSP)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
WB = REPO / "apps" / "agent-workbench"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> None:
    from playwright.sync_api import expect, sync_playwright

    dist = WB / "web" / "dist" / "index.html"
    assert dist.is_file(), f"Missing built React bundle: {dist} (run npm run build in apps/agent-workbench/web)"

    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="wb-react-browser-") as tmp_dir:
        tmp = Path(tmp_dir)
        env = {**os.environ, "PORT": str(port)}
        # Launch server with isolated temporary dataDir via small inline ESM bootstrap
        boot = (
            "import { createApp } from './server.mjs';"
            f"const app = createApp({{ dataDir: {json.dumps(str(tmp))}, invokeOverride: async ({{ provider, onLog }}) => {{"
            "  onLog('STREAM_LIVE_STEP_' + provider);"
            "  return 'MOCK_OUTPUT_' + provider;"
            "} });"
            f"app.server.listen({port}, '127.0.0.1', () => console.log('READY'));"
            "for (const s of ['SIGINT','SIGTERM']) process.on(s, () => app.close().then(() => process.exit(0)));"
        )
        proc = subprocess.Popen(
            ["node", "--input-type=module", "-e", boot],
            cwd=str(WB), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            ready = False
            deadline = time.time() + 10
            while time.time() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(f"Node server exited early: {proc.stderr.read() if proc.stderr else ''}")
                line = proc.stdout.readline() if proc.stdout else ""
                if "READY" in line:
                    ready = True
                    break
            assert ready, "Node server did not become READY"
            errors: list[str] = []
            bad_http: list[tuple[str, int]] = []
            with sync_playwright() as p:
                chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
                browser = p.chromium.launch(headless=True, executable_path=chrome if chrome.is_file() else None)
                page = browser.new_page(viewport={"width": 1440, "height": 960})
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
                page.on("response", lambda res: bad_http.append((res.url, res.status)) if res.status >= 400 else None)

                page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")
                expect(page.get_by_text("EnergyTrace · 多模型 Agent 工作台")).to_be_visible()
                expect(page.get_by_text("SSE 实时流在线")).to_be_visible(timeout=10000)

                # Register project via React UI -> SSE broadcasts updated state
                page.get_by_role("button", name="+ 添加项目目录").click()
                page.get_by_placeholder("项目名称").fill("全栈验证项目")
                page.get_by_placeholder("本机绝对路径（例如 D:\\EnergyTrace-Phase2）").fill(str(WB))
                page.get_by_role("button", name="注册项目").click()
                expect(page.locator("select").first).to_contain_text("全栈验证项目")

                # Update Codex reasoning effort & maxConcurrency via Settings modal -> SSE updates badges
                page.get_by_role("button", name="连接与模型设置").click()
                dlg = page.get_by_role("dialog", name="模型与连接设置")
                dlg.get_by_label("Codex 推理强度（可选覆盖）").select_option("high")
                dlg.get_by_label("并行任务最大并发槽位（1–4）").select_option("3")
                page.get_by_role("button", name="保存配置").click()
                expect(page.get_by_text("Codex 档位：high")).to_be_visible()
                expect(page.get_by_text("并发槽位 0/3")).to_be_visible()

                # Switch to Parallel Multi-Lane preset -> submit -> watch parallel Stage 1 swimlanes complete over SSE!
                page.get_by_role("button", name="并行多泳道开发").click()
                page.get_by_placeholder("描述架构范围、需要验证的指标或待审查文件…").fill("验证多泳道并行与 SSE 全链路")
                page.get_by_role("button", name="启动多模型协作").click()
                expect(page.get_by_text("Stage 1 · 3 泳道并行执行")).to_be_visible(timeout=10000)
                expect(page.get_by_text("STREAM_LIVE_STEP_codex")).to_be_visible(timeout=10000)
                expect(page.get_by_text("MOCK_OUTPUT_codex")).to_be_visible(timeout=10000)

                # Mobile viewport check (390x844)
                page.set_viewport_size({"width": 390, "height": 844})
                expect(page.get_by_text("SSE 实时流在线")).to_be_visible()

                browser.close()
            assert not errors, f"Console/CSP/page errors: {errors}"
            assert not bad_http, f"Failed HTTP responses: {bad_http}"
            print("WORKBENCH_REACT_SSE_BROWSER_PASSED")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
