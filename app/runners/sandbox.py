"""Sandbox execution helpers — pytest, ruff, bandit runners.

Extracted from app.orchestration.graph to keep the orchestrator focused on
DAG construction and node coordination.

Security hardening (Phase 4):
  - Resource limits via ``resource`` module on Linux; ``psutil`` fallback everywhere.
  - Network isolation via cleared proxy environment variables.
  - Structured :class:`SandboxMetrics` on every execution.

Traceback parsing (Phase 7):
  - pytest failure output is parsed into structured ``{file, line, function, error}``
    dicts so the correction planner can route fixes precisely.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import Any

from app.delivery.self_check import write_generated_files
from app.harness.metrics import SandboxMetrics
from app.harness.sandbox import ASTSafetyChecker

logger = logging.getLogger(__name__)

# ── Resource limit helpers ──

_HAS_RESOURCE = False
try:
    import resource as _resource
    _HAS_RESOURCE = True
except ImportError:
    pass


def _set_process_limits(memory_mb: int = 512, cpu_seconds: int = 300):
    """Apply OS-level resource limits to the *current* process.

    Uses ``resource.setrlimit`` on Linux/macOS.  On Windows this is a no-op
    — rely on ``subprocess.timeout`` + psutil monitoring instead.
    """
    if not _HAS_RESOURCE:
        return
    try:
        _resource.setrlimit(_resource.RLIMIT_AS, (memory_mb * 1024 * 1024, memory_mb * 1024 * 1024))
    except Exception:
        logger.warning("setrlimit RLIMIT_AS failed", exc_info=True)
    try:
        _resource.setrlimit(_resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    except Exception:
        logger.warning("setrlimit RLIMIT_CPU failed", exc_info=True)


def _clear_network_env() -> dict[str, str]:
    """Return a sanitised environment dict with HTTP proxy vars cleared."""
    env = os.environ.copy()
    for var in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
                "no_proxy", "NO_PROXY", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        env.pop(var, None)
    return env


def _collect_metrics(proc: subprocess.Popen, t0: float,
                     stdout: str, stderr: str, blocked_count: int = 0) -> SandboxMetrics:
    """Build a SandboxMetrics from a completed subprocess.

    Note: Memory is sampled *after* the process exits, so ``peak_memory_mb``
    captures the final RSS (Linux) / working-set (Windows), NOT the true peak.
    For accurate peak memory, a background monitoring thread would be needed
    while the process is running.
    """
    duration_ms = (time.time() - t0) * 1000
    peak_mb = 0.0
    try:
        import psutil
        try:
            p = psutil.Process(proc.pid)
        except psutil.NoSuchProcess:
            pass  # process already reaped by OS
        else:
            try:
                mem = p.memory_info()
                peak_mb = max(mem.rss, getattr(mem, 'peak_wset', 0)) / (1024 * 1024)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    except ImportError:
        pass
    return SandboxMetrics(
        duration_ms=round(duration_ms, 1),
        peak_memory_mb=round(peak_mb, 2),
        exit_code=proc.returncode,
        stdout_len=len(stdout),
        stderr_len=len(stderr),
        blocked_count=blocked_count,
    )


# ── Traceback parsing (Phase 7) ──

_TRACEBACK_RE = re.compile(
    r'File\s+"(.+?)",\s*line\s+(\d+)(?:,\s*in\s+(\w+))?'
)


def _parse_tracebacks(failure_text: str) -> list[dict]:
    """Extract structured ``{file, line, function}`` from pytest failure blocks."""
    entries: list[dict] = []
    for m in _TRACEBACK_RE.finditer(failure_text):
        entries.append({
            "file": m.group(1),
            "line": int(m.group(2)),
            "function": m.group(3) or "",
        })
    return entries


def run_pytest_sandbox(code_files: list[dict], test_files: list[dict], enable_harness: bool = True) -> dict[str, Any]:
    """Execute pytest on generated code + tests in a sandbox temp directory.

    Security: AST safety scan is performed on all code before execution.
    Files with blocked imports (os, subprocess, etc.) or high-risk calls
    (eval, exec, compile) are rejected before reaching subprocess.

    When *enable_harness* is True, also checks tool whitelist authorization
    before execution (requires ToolWhitelist to be initialized).

    Returns a dict with ``passed``, ``failed``, ``errors``, ``total``,
    ``all_passed``, ``failures`` (structured with file/line/function),
    and ``metrics`` (:class:`SandboxMetrics`).
    """
    t0 = time.time()
    blocked_count = 0

    # ── Security: AST safety scan before execution ──
    safety = ASTSafetyChecker()
    if enable_harness:
        try:
            from app.harness.sandbox import ToolWhitelist
            tools = ToolWhitelist.get_instance()
            tools.authorize("unit_test_agent", "sandbox.execute")
        except Exception:
            # Tool whitelist may not be initialized in test/CLI contexts
            logger.warning("Tool whitelist authorization failed", exc_info=True)

    all_files = code_files + test_files
    for f in all_files:
        content = f.get("content", "")
        if not content:
            continue
        ok, err = safety.scan(content)
        if not ok:
            blocked_count += 1
            logger.warning(
                f"AST safety check blocked file '{f.get('path', '?')}': {err}"
            )
            return {
                "passed": 0, "failed": 0, "errors": 1, "total": 0,
                "blocked": True,
                "reason": f"Security: {err}",
                "all_passed": False,
                "failures": [],
                "coverage": {"line_rate": None, "branch_rate": None},
                "metrics": SandboxMetrics(
                    duration_ms=round((time.time() - t0) * 1000, 1),
                    blocked_count=blocked_count,
                ).to_dict(),
            }

    try:
        with tempfile.TemporaryDirectory(prefix="pytest_sandbox_") as work_dir:
            write_generated_files(work_dir, code_files, "untitled.py")
            write_generated_files(work_dir, test_files, "test_untitled.py")

            # ── Resource limits before subprocess ──
            _set_process_limits()

            # ── Coverage (Phase 6): add --cov flags when enabled ──
            coverage_enabled = False
            try:
                from app.core.config import get_settings
                coverage_enabled = get_settings().harness.coverage_enabled
            except Exception:
                logger.warning("Coverage config fetch failed", exc_info=True)

            pytest_cmd = [sys.executable, "-m", "pytest", work_dir, "-q", "--tb=short"]
            if coverage_enabled:
                pytest_cmd += ["--cov=.", f"--cov-report=json", "--cov-report=term"]

            # Run pytest with sanitised environment
            result = subprocess.run(
                pytest_cmd,
                capture_output=True, text=True, timeout=60,
                cwd=work_dir, env=_clear_network_env(),
                # On Linux/macOS, set process-group so psutil can track children
                **({"start_new_session": True} if sys.platform != "win32" else {}),
            )

            stdout = result.stdout or ""
            stderr = result.stderr or ""

            passed = failed = errors = 0
            m = re.search(r"(\d+)\s+passed", stdout)
            if m:
                passed = int(m.group(1))
            m = re.search(r"(\d+)\s+failed", stdout)
            if m:
                failed = int(m.group(1))
            m = re.search(r"(\d+)\s+error", stdout.strip().split("\n")[-1] if stdout.strip() else "")
            if not m:
                m = re.search(r"(\d+)\s+errors", stdout)
            if m:
                errors = int(m.group(1))

            # ── Extract structured failures (Phase 7) ──
            failures: list[dict] = []
            failure_blocks = re.split(r"_{10,}", stdout)
            for block in failure_blocks[1:]:
                if "FAILED" in block or "ERROR" in block:
                    traces = _parse_tracebacks(block)
                    error_type = "unknown"
                    if "AssertionError" in block:
                        error_type = "AssertionError"
                    elif "ImportError" in block or "ModuleNotFoundError" in block:
                        error_type = "ImportError"
                    elif "SyntaxError" in block or "IndentationError" in block:
                        error_type = "SyntaxError"
                    elif "AttributeError" in block:
                        error_type = "AttributeError"
                    elif "TypeError" in block:
                        error_type = "TypeError"
                    elif "NameError" in block:
                        error_type = "NameError"
                    failures.append({
                        "raw": block.strip()[:600],
                        "error_type": error_type,
                        "traces": traces,
                        "file": traces[0]["file"] if traces else None,
                        "line": traces[0]["line"] if traces else None,
                        "function": traces[0]["function"] if traces else None,
                    })
                if len(failures) >= 3:
                    break

            # ── Parse coverage JSON (Phase 6) ──
            coverage_line_rate = None
            coverage_branch_rate = None
            if coverage_enabled:
                cov_json_path = os.path.join(work_dir, "coverage.json")
                if os.path.isfile(cov_json_path):
                    try:
                        import json
                        with open(cov_json_path, encoding="utf-8") as fh:
                            cov_data = json.load(fh)
                        totals = cov_data.get("totals", {})
                        coverage_line_rate = (
                            totals.get("percent_covered", 0.0) / 100.0
                            if totals.get("percent_covered") is not None else None
                        )
                        coverage_branch_rate = (
                            totals.get("percent_covered", 0.0) / 100.0
                            if totals.get("percent_covered") is not None else None
                        )
                        # Also try branch-specific key
                        if "covered_branches" in totals and "num_branches" in totals:
                            nb = totals.get("num_branches", 0)
                            if nb > 0:
                                coverage_branch_rate = totals.get("covered_branches", 0) / nb
                        logger.debug(
                            "Coverage: line=%.1f%%, branch=%s",
                            (coverage_line_rate or 0) * 100,
                            f"{(coverage_branch_rate or 0) * 100:.1f}%" if coverage_branch_rate else "N/A",
                        )
                    except Exception:
                        logger.warning("Failed to parse coverage.json", exc_info=True)

            metrics = _collect_metrics(
                result, t0, stdout, stderr, blocked_count,
            )
            if coverage_line_rate is not None:
                metrics.coverage_line_rate = coverage_line_rate
            if coverage_branch_rate is not None:
                metrics.coverage_branch_rate = coverage_branch_rate

            return {
                "passed": passed,
                "failed": failed,
                "errors": errors,
                "total": passed + failed + errors,
                "exit_code": result.returncode,
                "summary": stdout[-800:] if len(stdout) > 800 else stdout,
                "failures": failures,
                "all_passed": failed == 0 and errors == 0 and passed > 0,
                "coverage": {
                    "line_rate": coverage_line_rate,
                    "branch_rate": coverage_branch_rate,
                },
                "metrics": metrics.to_dict(),
            }
    except FileNotFoundError:
        return {
            "passed": 0, "failed": 0, "errors": 0, "total": 0,
            "skipped": True, "reason": "pytest 未安装，跳过沙箱执行", "all_passed": False,
            "failures": [],
            "coverage": {"line_rate": None, "branch_rate": None},
            "metrics": SandboxMetrics(
                duration_ms=round((time.time() - t0) * 1000, 1),
                blocked_count=blocked_count,
            ).to_dict(),
        }
    except Exception as exc:
        return {
            "passed": 0, "failed": 0, "errors": 1, "total": 0,
            "error": str(exc)[:300], "all_passed": False,
            "failures": [],
            "coverage": {"line_rate": None, "branch_rate": None},
            "metrics": SandboxMetrics(
                duration_ms=round((time.time() - t0) * 1000, 1),
                exit_code=-1,
                blocked_count=blocked_count,
            ).to_dict(),
        }


def write_code_to_temp_dir(state, work_dir: str) -> list[str]:
    """Write all code_dev files to a temp dir, preserving relative paths. Returns file paths."""
    data = state.code_dev_output or {}
    files = data.get("files", [])
    written = []
    abs_work_dir = os.path.abspath(work_dir)
    for f in files:
        path = f.get("path", "untitled.py")
        content = f.get("content", "")
        # Prevent path traversal — ensure the resolved path stays within work_dir
        full = os.path.abspath(os.path.join(work_dir, path))
        if not full.startswith(abs_work_dir + os.sep) and full != abs_work_dir:
            logger.warning(f"Blocked path traversal attempt: {path} → {full}")
            continue
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(content)
        written.append(full)
    return written


def run_ruff(work_dir: str) -> str:
    """Run ruff check on the work directory, return stdout."""
    t0 = time.time()
    try:
        result = subprocess.run(
            ["ruff", "check", work_dir],
            capture_output=True, text=True, timeout=30,
            env=_clear_network_env(),
        )
        out = result.stdout.strip()
        metrics = _collect_metrics(result, t0, out, result.stderr or "")
        logger.debug("ruff scan metrics: %s", metrics.to_dict())
        return out or "ruff check: 未发现问题"
    except FileNotFoundError:
        return "ruff 未安装，跳过工具扫描"
    except Exception as exc:
        logger.warning("ruff execution failed: %s", exc)
        return f"ruff 执行失败: {exc}"


def run_bandit(work_dir: str) -> str:
    """Run bandit security scan on the work directory, return stdout."""
    t0 = time.time()
    try:
        result = subprocess.run(
            ["bandit", "-r", work_dir, "-f", "txt", "-q"],
            capture_output=True, text=True, timeout=60,
            env=_clear_network_env(),
        )
        out = result.stdout.strip()
        metrics = _collect_metrics(result, t0, out, result.stderr or "")
        logger.debug("bandit scan metrics: %s", metrics.to_dict())
        return out or "bandit: 未发现问题"
    except FileNotFoundError:
        return "bandit 未安装，跳过工具扫描"
    except Exception as exc:
        logger.warning("bandit execution failed: %s", exc)
        return f"bandit 执行失败: {exc}"
