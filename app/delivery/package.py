from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from typing import Any


def build_package_manifest(
    *,
    state: Any,
    version: int,
    package_files: list[str],
    imports_list: list[str],
    quality_score: int,
    delivery_self_check: dict,
    package_verification: dict | None = None,
) -> dict:
    """Build a machine-readable delivery manifest."""

    return {
        "schema_version": "1.0",
        "task_id": state.task_id,
        "version": version,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "requirement": state.requirement,
        "quality_score": quality_score,
        "self_check_status": (delivery_self_check or {}).get("status", "unknown"),
        "post_package_status": (package_verification or {}).get("status", "pending"),
        "fix_count": state.fix_count,
        "files": sorted(package_files),
        "file_counts": {
            "code": len((state.code_dev_output or {}).get("files", [])),
            "tests": len((state.unit_test_output or {}).get("tests", [])),
            "reports": len([path for path in package_files if "/reports/" in path.replace("\\", "/")]),
            "docs": len([path for path in package_files if "/docs/" in path.replace("\\", "/")]),
        },
        "dependencies": imports_list,
        "tests": [item.get("path", "") for item in (state.unit_test_output or {}).get("tests", [])],
        "agent_confidences": state.agent_confidences,
        "node_timings": state.node_timings,
        "prompt_versions": _collect_prompt_versions(state),
        "artifacts": {
            "quality_report": "reports/quality_report.md",
            "self_check": "reports/delivery_self_check.md",
            "post_package_verification": "reports/post_package_verification.md",
            "arbitration": "reports/arbitration.json",
        },
    }


# ── ZIP bomb protection constants ──
_MAX_ZIP_TOTAL_SIZE = 100 * 1024 * 1024      # 100 MB uncompressed total
_MAX_ZIP_FILE_SIZE = 50 * 1024 * 1024         # 50 MB per file
_MAX_ZIP_FILE_COUNT = 1000                    # max entries in archive


def verify_zip_package(zip_bytes: bytes, root_prefix: str) -> dict:
    """Extract the ZIP and verify the packaged artifact as a user would receive it.

    Includes ZIP bomb protection: rejects archives exceeding total size,
    individual file size, or file count limits before extraction.
    """

    result = {
        "status": "passed",
        "all_passed": True,
        "issues": [],
        "structure_check": {},
        "compile_check": {},
        "pytest_collect": {},
    }
    try:
        with tempfile.TemporaryDirectory(prefix="delivery_zip_verify_") as work_dir:
            zip_path = os.path.join(work_dir, "package.zip")
            with open(zip_path, "wb") as handle:
                handle.write(zip_bytes)
            with zipfile.ZipFile(zip_path) as zf:
                # ── ZIP bomb guard: validate sizes before extraction ──
                infos = zf.infolist()
                if len(infos) > _MAX_ZIP_FILE_COUNT:
                    raise ValueError(
                        f"ZIP contains {len(infos)} entries, exceeds limit of {_MAX_ZIP_FILE_COUNT}"
                    )
                total_uncompressed = 0
                for info in infos:
                    if info.file_size > _MAX_ZIP_FILE_SIZE:
                        raise ValueError(
                            f"ZIP entry '{info.filename}' is {info.file_size} bytes, "
                            f"exceeds per-file limit of {_MAX_ZIP_FILE_SIZE}"
                        )
                    total_uncompressed += info.file_size
                    if total_uncompressed > _MAX_ZIP_TOTAL_SIZE:
                        raise ValueError(
                            f"ZIP uncompressed total {total_uncompressed} bytes "
                            f"exceeds limit of {_MAX_ZIP_TOTAL_SIZE}"
                        )

                zf.extractall(work_dir)
                names = zf.namelist()

            package_root = os.path.join(work_dir, root_prefix)
            structure_check = check_package_structure(names, root_prefix)
            compile_check = check_package_compile(package_root)
            collect_check = check_package_pytest_collection(package_root)
            result["structure_check"] = structure_check
            result["compile_check"] = compile_check
            result["pytest_collect"] = collect_check

            for section in (structure_check, compile_check, collect_check):
                result["issues"].extend(section.get("issues", []))
            hard_failed = not structure_check.get("passed", False) or not compile_check.get("passed", False)
            if hard_failed:
                result["status"] = "failed"
                result["all_passed"] = False
            elif result["issues"]:
                result["status"] = "warning"
            return result
    except Exception as exc:
        return {
            **result,
            "status": "failed",
            "all_passed": False,
            "issues": [f"ZIP 后验证异常: {str(exc)[:300]}"],
        }


def check_package_structure(names: list[str], root_prefix: str) -> dict:
    required = [
        f"{root_prefix}/OVERVIEW.md",
        f"{root_prefix}/requirements.txt",
        f"{root_prefix}/Makefile",
        f"{root_prefix}/Dockerfile",
        f"{root_prefix}/manifest.json",
        f"{root_prefix}/reports/quality_report.md",
        f"{root_prefix}/reports/delivery_self_check.md",
    ]
    present = set(names)
    missing = [path for path in required if path not in present]
    return {
        "passed": not missing,
        "checked": len(required),
        "missing": missing,
        "issues": [f"交付包缺少必要文件: {path}" for path in missing],
    }


def check_package_compile(package_root: str) -> dict:
    code_dir = os.path.join(package_root, "code")
    if not os.path.isdir(code_dir):
        return {"passed": True, "skipped": True, "issues": ["交付包无 code/ 目录，跳过 compileall"]}
    proc = subprocess.run(  # nosec — compileall is safe, runs in sandbox directory
        [sys.executable, "-m", "compileall", "-q", code_dir],
        capture_output=True,
        text=True,
        timeout=45,
        cwd=package_root,
    )
    output = f"{proc.stdout}\n{proc.stderr}".strip()
    return {
        "passed": proc.returncode == 0,
        "exit_code": proc.returncode,
        "summary": output[-1200:],
        "issues": [] if proc.returncode == 0 else [f"compileall 失败: {output[-500:]}"],
    }


def check_package_pytest_collection(package_root: str) -> dict:
    tests_dir = os.path.join(package_root, "tests")
    if not os.path.isdir(tests_dir):
        return {"passed": True, "skipped": True, "collected": 0, "issues": ["交付包无 tests/ 目录，跳过 pytest collect"]}
    env = os.environ.copy()
    env["PYTHONPATH"] = os.path.join(package_root, "code") + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(  # nosec — pytest --collect-only is safe, runs in sandbox directory
        [sys.executable, "-m", "pytest", "--collect-only", "-q", tests_dir],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=package_root,
        env=env,
    )
    output = f"{proc.stdout}\n{proc.stderr}".strip()
    collected = _parse_collected_tests(output)
    passed = proc.returncode == 0 and collected > 0
    return {
        "passed": passed,
        "collected": collected,
        "exit_code": proc.returncode,
        "summary": output[-1200:],
        "issues": [] if passed else ["交付包 pytest collect 未通过或未发现测试"],
    }


def fmt_package_verification_md(result: dict) -> str:
    status = result.get("status", "unknown")
    badge = {"passed": "✅ 通过", "warning": "⚠️ 警告", "failed": "🔴 失败"}.get(status, status)
    structure = result.get("structure_check", {})
    compile_check = result.get("compile_check", {})
    collect = result.get("pytest_collect", {})
    lines = [
        "# ZIP 后验证报告",
        "",
        f"**状态**: {badge}",
        "",
        "| 检查项 | 结果 | 摘要 |",
        "|--------|------|------|",
        f"| 结构清单 | {'通过' if structure.get('passed') else '失败'} | missing={len(structure.get('missing', []))} |",
        f"| compileall | {'通过' if compile_check.get('passed') else '失败/跳过'} | exit_code={compile_check.get('exit_code', '-')} |",
        f"| pytest collect | {'通过' if collect.get('passed') else '失败/跳过'} | collected={collect.get('collected', 0)}, exit_code={collect.get('exit_code', '-')} |",
    ]
    if result.get("issues"):
        lines.extend(["", "## 问题清单"])
        lines.extend(f"- {issue}" for issue in result.get("issues", [])[:20])
    if collect.get("summary"):
        lines.extend(["", "## pytest collect 输出", "", "```text", collect.get("summary", ""), "```"])
    if compile_check.get("summary"):
        lines.extend(["", "## compileall 输出", "", "```text", compile_check.get("summary", ""), "```"])
    return "\n".join(lines)


def should_block_delivery(mode: str, delivery_self_check: dict, package_verification: dict) -> bool:
    """Return True when delivery should stop instead of publishing ZIP metadata."""

    if mode != "block":
        return False
    return (
        (delivery_self_check or {}).get("status") == "failed"
        or (package_verification or {}).get("status") == "failed"
    )


def _parse_collected_tests(output: str) -> int:
    match = re.search(r"(\d+)\s+tests?\s+collected", output)
    if not match:
        match = re.search(r"collected\s+(\d+)\s+items?", output)
    return int(match.group(1)) if match else 0


def _collect_prompt_versions(state: Any) -> dict:
    result = {}
    for role in state.agent_confidences:
        result[role] = "v1"
    return result


def manifest_json(manifest: dict) -> str:
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
