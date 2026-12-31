# 全栈工程化前端、SSE 实时流、JWT 认证与容器部署指南

[English](#english) · [跨厂投资组合优化](opsd-portfolio-optimization.md) · [平台主说明](工业能源智能决策平台.md)

## 一、本次补齐的三大全栈能力

1. **多 Agent 协作台：SSE 实时流 + React 19 + TypeScript + Tailwind 前端**（`apps/agent-workbench/`）
   - 后端 `server.mjs` 新增标准 `GET /api/events`（Server-Sent Events），替代定时轮询，按 `state` / `job.updated` / `job.log` / `ping` 四类事件实时推送，具备 32 并发连接上限（超限 429）、双密钥脱敏、`codexReasoningEffort` 白名单校验与优雅关闭防挂死机制。
   - 前端 `apps/agent-workbench/web/` 采用 React 19 + TypeScript（`strict`）+ Vite 6 + Tailwind CSS v4，`useWorkbenchStream` Hook 支持单调序号增量合并与指数退避重连，同时保持严格 CSP 兼容与 `/legacy` 原版页面回退。
2. **能迹决策平台：React 19 + TypeScript 跨厂投资组合看板（`/studio`）与 HS256 JWT 认证**
   - `apps/api/auth.py` 与 `apps/api/routers/auth.py` 新增可选 `ENERGY_AUTH_MODE=jwt`（100% 保留既有 `disabled` / `token` 模式与 v1 `/openapi.json` 33 条路径冻结）：纯标准库实现 RFC 7519/8725 HS256 签名（拒绝 `alg=none` 与弱密钥）、PBKDF2-SHA256 密码哈希、HttpOnly `SameSite=Lax` Refresh Cookie 原子轮换（支持内存锁或 Redis `SET NX EX`）与实时权限重载。
   - `apps/web/portfolio-studio/` 提供独立 React + TypeScript 现代前端（挂载于 `/studio/`，不改动现有 `/decisions`），Access Token 仅驻留运行内存，覆盖预算有效前沿交互图、CSV 批量导入、SHA-256 立项审批、原子下发与三口径（锁定预计 / 历史演练 / 现场实测）执行追踪。
3. **生产容器化与反向代理部署栈**（`infrastructure/docker/fullstack/`）
   - `Dockerfile.backend`（非 root 用户运行 FastAPI）、`Dockerfile.frontend`（多阶段 Node 构建 → Nginx）、`nginx.conf`（SSE 关闭缓冲、登录接口限流、不可变静态资源缓存、HTTPS TLS 模板）与 `docker-compose.fullstack.yml`（仅 Nginx 对外暴露端口，MySQL / Redis / FastAPI 隔离在内网，SQLite 审批与任务账本通过 `decisions_data` 持久卷持久化）。

## 二、本地开发与构建命令

```powershell
# 1. 构建多 Agent 协作台 React+TS 前端并运行 17 项 Node 回归（含真实 SSE 与路径边界）
cd apps/agent-workbench/web && npm install && npm run build
cd .. && node --test test/workbench.test.mjs

# 2. 构建能迹 React+TS 跨厂组合看板（挂载于 http://127.0.0.1:8020/studio/）
cd apps/web/portfolio-studio && npm install && npm run build

# 3. 运行 JWT 安全与 v1 冻结回归
python -m pytest -v tests/test_jwt_auth.py tests/test_portfolio_dispatch.py tests/test_portfolio_ledger.py

# 4. 启动 Docker Compose 全栈生产栈（先复制并填写 .env）
cp infrastructure/docker/fullstack/.env.fullstack.example infrastructure/docker/fullstack/.env
docker compose -f infrastructure/docker/fullstack/docker-compose.fullstack.yml up -d --build
```

---

## English

### Full-Stack Additions

1. **Agent Workbench (`apps/agent-workbench/`)**: Standard SSE streaming (`GET /api/events` with 32-client cap, heartbeat cleanup, idempotent graceful shutdown, multi-secret scrubbing, allowlisted `codexReasoningEffort`) paired with a strict React 19 + TypeScript + Vite + Tailwind CSS v4 frontend (`apps/agent-workbench/web/`).
2. **EnergyTrace JWT Auth & Portfolio Studio (`apps/api/routers/auth.py`, `apps/web/portfolio-studio/`)**: Optional `ENERGY_AUTH_MODE=jwt` using Python stdlib HS256 JWT + PBKDF2-SHA256 password hashes + atomic HttpOnly refresh rotation (memory or Redis `SET NX EX`) + live permission reload on refresh, keeping `disabled`/`token` modes and the frozen 33-path v1 OpenAPI untouched. Mounted React + TypeScript Portfolio Studio at `/studio/` keeps access tokens strictly in memory and separates locked estimates, replay comparisons, and verified field savings.
3. **Production Deployment Stack (`infrastructure/docker/fullstack/`)**: Non-root FastAPI backend Dockerfile, multi-stage Node-to-Nginx frontend Dockerfile, SSE-safe & login-rate-limited `nginx.conf` with TLS template, and isolated-network `docker-compose.fullstack.yml` with persistent `decisions_data` SQLite volume alongside Redis and MySQL.
