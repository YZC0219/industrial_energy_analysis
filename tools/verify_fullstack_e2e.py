"""Unified full-stack health verification runner.

Validates Docker Compose & Nginx deployment files, GitHub Actions full-stack CI YAML,
Agent Workbench Node regression tests, optional frontend TypeScript typechecks, and
backend JWT, observability, portfolio dispatch/replan/uncertainty, and enterprise
telemetry/carbon pytest suites.

Usage:
    python -m tools.verify_fullstack_e2e [--skip-npm]
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - optional fallback when PyYAML is absent
    yaml = None

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_COMPOSE_SERVICES = ("nginx", "backend", "redis", "mysql")
REQUIRED_COMPOSE_VOLUME = "decisions_data"
REQUIRED_WORKFLOW_JOBS = ("frontend-and-workbench", "backend-jwt-and-compose")
FRONTEND_APPS = (
    ("frontend_typecheck_agent_workbench", Path("apps/agent-workbench/web")),
    ("frontend_typecheck_portfolio_studio", Path("apps/web/portfolio-studio")),
)


def _tail_lines(text: str, limit: int = 8) -> list[str]:
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    return lines[-limit:] if len(lines) > limit else lines


def _run_subprocess(cmd: list[str], cwd: Path) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        return {
            "passed": False,
            "status": "failed",
            "command": cmd,
            "cwd": str(cwd),
            "returncode": None,
            "duration_ms": duration_ms,
            "error": str(exc),
        }

    duration_ms = round((time.perf_counter() - started) * 1000, 1)
    # On Windows a native fault can be reported even when pytest exits with code zero.
    fatal = any(line.startswith(("Windows fatal exception:", "Fatal Python error:"))
                for line in proc.stderr.splitlines())
    passed = proc.returncode == 0 and not fatal
    result: dict[str, Any] = {
        "passed": passed,
        "status": "passed" if passed else "failed",
        "command": cmd,
        "cwd": str(cwd),
        "returncode": proc.returncode,
        "duration_ms": duration_ms,
        "stdout_tail": _tail_lines(proc.stdout),
    }
    if fatal:
        result["error"] = "Native fault reported on stderr"
    stderr_tail = _tail_lines(proc.stderr)
    if stderr_tail:
        result["stderr_tail"] = stderr_tail
    return result


def check_docker_fullstack(root: Path = ROOT) -> dict[str, Any]:
    compose_path = root / "infrastructure" / "docker" / "fullstack" / "docker-compose.fullstack.yml"
    nginx_path = root / "infrastructure" / "docker" / "fullstack" / "nginx.conf"
    errors: list[str] = []
    details: dict[str, Any] = {
        "compose_path": str(compose_path),
        "nginx_path": str(nginx_path),
        "yaml_parser": "pyyaml" if yaml is not None else "fallback",
    }

    if not compose_path.is_file():
        errors.append(f"Missing compose file: {compose_path}")
    if not nginx_path.is_file():
        errors.append(f"Missing nginx config: {nginx_path}")
    else:
        nginx_text = nginx_path.read_text(encoding="utf-8")
        details["nginx_bytes"] = len(nginx_text.encode("utf-8"))
        if not nginx_text.strip():
            errors.append("nginx.conf is empty")

    if compose_path.is_file():
        raw_text = compose_path.read_text(encoding="utf-8")
        if yaml is not None:
            try:
                doc = yaml.safe_load(raw_text)
            except Exception as exc:
                errors.append(f"Failed to parse compose YAML: {exc}")
                doc = None

            if not isinstance(doc, dict):
                if not errors:
                    errors.append("Compose YAML root must be a mapping")
            else:
                services = doc.get("services")
                if not isinstance(services, dict):
                    errors.append("Compose YAML missing 'services' mapping")
                else:
                    found_services = sorted(services.keys())
                    details["services"] = found_services
                    missing = [svc for svc in REQUIRED_COMPOSE_SERVICES if svc not in services]
                    if missing:
                        errors.append(f"Missing required compose services: {missing}")

                    backend_cfg = services.get("backend")
                    backend_volumes = (
                        backend_cfg.get("volumes") if isinstance(backend_cfg, dict) else None
                    ) or []
                    has_backend_mount = any(
                        f"{REQUIRED_COMPOSE_VOLUME}:" in str(item) for item in backend_volumes
                    )
                    details["backend_mounts_decisions_data"] = has_backend_mount
                    if not has_backend_mount:
                        errors.append(
                            f"backend service does not mount {REQUIRED_COMPOSE_VOLUME} volume"
                        )

                    backend_env = (
                        backend_cfg.get("environment") if isinstance(backend_cfg, dict) else None
                    )
                    if isinstance(backend_env, dict):
                        raw_ent_db = backend_env.get("ENERGY_ENTERPRISE_DB")
                        has_enterprise_db = raw_ent_db is not None and bool(str(raw_ent_db).strip())
                    elif isinstance(backend_env, list):
                        has_enterprise_db = any(
                            str(item).startswith("ENERGY_ENTERPRISE_DB=")
                            and bool(str(item).split("=", 1)[1].strip())
                            for item in backend_env
                        )
                    else:
                        has_enterprise_db = False
                    details["backend_sets_enterprise_db"] = has_enterprise_db
                    if not has_enterprise_db:
                        errors.append(
                            "backend service environment does not configure ENERGY_ENTERPRISE_DB"
                        )

                volumes = doc.get("volumes")
                if not isinstance(volumes, dict) or REQUIRED_COMPOSE_VOLUME not in volumes:
                    errors.append(
                        f"Compose YAML missing top-level '{REQUIRED_COMPOSE_VOLUME}' volume"
                    )
                else:
                    details["volumes"] = sorted(volumes.keys())
        else:
            for svc in REQUIRED_COMPOSE_SERVICES:
                if f"  {svc}:" not in raw_text:
                    errors.append(f"Missing required compose service (fallback check): {svc}")
            if f"{REQUIRED_COMPOSE_VOLUME}:" not in raw_text:
                errors.append(
                    f"Missing required volume (fallback check): {REQUIRED_COMPOSE_VOLUME}"
                )
            has_enterprise_db = (
                "ENERGY_ENTERPRISE_DB:" in raw_text or "ENERGY_ENTERPRISE_DB=" in raw_text
            )
            details["backend_sets_enterprise_db"] = has_enterprise_db
            if not has_enterprise_db:
                errors.append(
                    "backend service environment does not configure ENERGY_ENTERPRISE_DB (fallback check)"
                )

    passed = not errors
    result: dict[str, Any] = {
        "name": "docker_fullstack_stack",
        "passed": passed,
        "status": "passed" if passed else "failed",
        "details": details,
    }
    if errors:
        result["errors"] = errors
    return result


def check_ci_workflow(root: Path = ROOT) -> dict[str, Any]:
    workflow_path = root / ".github" / "workflows" / "fullstack.yml"
    errors: list[str] = []
    details: dict[str, Any] = {
        "workflow_path": str(workflow_path),
        "yaml_parser": "pyyaml" if yaml is not None else "fallback",
    }

    if not workflow_path.is_file():
        errors.append(f"Missing workflow file: {workflow_path}")
    else:
        raw_text = workflow_path.read_text(encoding="utf-8")
        if yaml is not None:
            try:
                doc = yaml.safe_load(raw_text)
            except Exception as exc:
                errors.append(f"Failed to parse workflow YAML: {exc}")
                doc = None

            if not isinstance(doc, dict):
                if not errors:
                    errors.append("Workflow YAML root must be a mapping")
            else:
                # PyYAML (YAML 1.1) parses unquoted `on:` as boolean True.
                has_trigger = "on" in doc or True in doc
                if not has_trigger:
                    errors.append("Workflow YAML missing 'on' trigger block")
                jobs = doc.get("jobs")
                if not isinstance(jobs, dict):
                    errors.append("Workflow YAML missing 'jobs' mapping")
                else:
                    details["jobs"] = sorted(jobs.keys())
                    missing_jobs = [job for job in REQUIRED_WORKFLOW_JOBS if job not in jobs]
                    if missing_jobs:
                        errors.append(f"Workflow YAML missing required jobs: {missing_jobs}")
        else:
            for job in REQUIRED_WORKFLOW_JOBS:
                if f"  {job}:" not in raw_text:
                    errors.append(f"Workflow YAML missing job (fallback check): {job}")

    passed = not errors
    result: dict[str, Any] = {
        "name": "ci_workflow_fullstack",
        "passed": passed,
        "status": "passed" if passed else "failed",
        "details": details,
    }
    if errors:
        result["errors"] = errors
    return result


def check_workbench_node_tests(root: Path = ROOT) -> dict[str, Any]:
    workbench_dir = root / "apps" / "agent-workbench"
    node_bin = shutil.which("node") or "node"
    outcome = _run_subprocess([node_bin, "--test", "test/workbench.test.mjs"], cwd=workbench_dir)
    return {"name": "agent_workbench_node_tests", **outcome}


def _resolve_npm_bin() -> str:
    if os.name == "nt":
        return shutil.which("npm.cmd") or shutil.which("npm") or "npm.cmd"
    return shutil.which("npm") or "npm"


def check_frontend_typecheck(
    name: str, rel_dir: Path, *, skip_npm: bool, root: Path = ROOT
) -> dict[str, Any]:
    app_dir = root / rel_dir
    if skip_npm:
        return {
            "name": name,
            "passed": True,
            "status": "skipped",
            "cwd": str(app_dir),
            "reason": "--skip-npm specified",
        }
    if not (app_dir / "node_modules").is_dir():
        return {
            "name": name,
            "passed": True,
            "status": "skipped",
            "cwd": str(app_dir),
            "reason": "node_modules directory not present",
        }
    npm_bin = _resolve_npm_bin()
    outcome = _run_subprocess([npm_bin, "run", "typecheck"], cwd=app_dir)
    return {"name": name, **outcome}


def check_backend_pytest(root: Path = ROOT) -> dict[str, Any]:
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "tests/test_jwt_auth.py",
        "tests/test_ops_observability.py",
        "tests/test_portfolio_dispatch.py",
        "tests/test_portfolio_replan.py",
        "tests/test_replan_calendar.py",
        "tests/test_portfolio_uncertainty.py",
        "tests/test_enterprise_data.py",
        "tests/test_enterprise_analytics_carbon.py",
    ]
    outcome = _run_subprocess(cmd, cwd=root)
    return {"name": "backend_pytest_jwt_and_dispatch", **outcome}


def run_verification(*, skip_npm: bool = False, root: Path = ROOT) -> dict[str, Any]:
    checks: list[dict[str, Any]] = [
        check_docker_fullstack(root),
        check_ci_workflow(root),
        check_workbench_node_tests(root),
    ]
    for check_name, rel_dir in FRONTEND_APPS:
        checks.append(check_frontend_typecheck(check_name, rel_dir, skip_npm=skip_npm, root=root))
    checks.append(check_backend_pytest(root))

    passed_count = sum(1 for item in checks if item["status"] == "passed")
    skipped_count = sum(1 for item in checks if item["status"] == "skipped")
    failed_count = sum(1 for item in checks if item["status"] == "failed")
    all_passed = all(bool(item["passed"]) for item in checks)

    return {
        "all_passed": all_passed,
        "root": str(root),
        "skip_npm": skip_npm,
        "summary": {
            "total": len(checks),
            "passed": passed_count,
            "skipped": skipped_count,
            "failed": failed_count,
        },
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run full-stack configuration, frontend/workbench, and backend health checks."
    )
    parser.add_argument(
        "--skip-npm",
        action="store_true",
        help="Skip npm run typecheck in frontend workspaces.",
    )
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    report = run_verification(skip_npm=args.skip_npm)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
