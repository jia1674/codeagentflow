from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile

from app.delivery.manifests import dependency_mapping, generate_requirements_txt


def write_generated_files(work_dir: str, files: list[dict], default_name: str) -> list[str]:
    """Write generated files into a temp directory and return absolute paths."""
    written = []
    for item in files:
        rel_path = item.get("path", default_name)
        content = item.get("content", "")
        full_path = os.path.abspath(os.path.join(work_dir, rel_path))
        if not full_path.startswith(os.path.abspath(work_dir)):
            continue
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "w", encoding="utf-8") as handle:
            handle.write(content)
        written.append(full_path)
    return written


def run_delivery_self_check(code_files: list[dict], test_files: list[dict], imports_list: list[str]) -> dict:
    """Run pre-delivery import, pytest collection, and dependency checks."""
    result = {
        "status": "passed",
        "all_passed": True,
        "issues": [],
        "import_check": {},
        "pytest_collect": {},
        "dependency_check": {},
    }
    try:
        with tempfile.TemporaryDirectory(prefix="delivery_self_check_") as work_dir:
            write_generated_files(work_dir, code_files, "untitled.py")
            write_generated_files(work_dir, test_files, "test_untitled.py")

            import_check = check_generated_imports(work_dir, code_files)
            collect_check = check_pytest_collection(work_dir, test_files)
            dependency_check = check_generated_dependencies(imports_list)

            result["import_check"] = import_check
            result["pytest_collect"] = collect_check
            result["dependency_check"] = dependency_check

            for section in (import_check, collect_check, dependency_check):
                result["issues"].extend(section.get("issues", []))

            hard_failed = not import_check.get("passed", False) or not collect_check.get("passed", False)
            warned = bool(result["issues"]) or dependency_check.get("warnings")
            if hard_failed:
                result["status"] = "failed"
                result["all_passed"] = False
            elif warned:
                result["status"] = "warning"
                result["all_passed"] = True
            return result
    except Exception as exc:
        return {
            **result,
            "status": "failed",
            "all_passed": False,
            "issues": [f"自检执行异常: {str(exc)[:300]}"],
        }


def check_generated_imports(work_dir: str, code_files: list[dict]) -> dict:
    modules = []
    for item in code_files:
        path = item.get("path", "")
        if not path.endswith(".py") or os.path.basename(path) == "__init__.py":
            continue
        modules.append(path[:-3].replace("\\", ".").replace("/", "."))
    if not modules:
        return {"passed": True, "checked": 0, "failures": [], "issues": ["未生成 Python 代码文件，跳过 import 检查"]}

    script = (
        "import importlib, json, sys\n"
        f"mods = {json.dumps(modules)}\n"
        "failures = []\n"
        "for mod in mods:\n"
        "    try:\n"
        "        importlib.import_module(mod)\n"
        "    except Exception as exc:\n"
        "        failures.append({'module': mod, 'error': f'{type(exc).__name__}: {exc}'})\n"
        "print(json.dumps(failures, ensure_ascii=False))\n"
        "sys.exit(1 if failures else 0)\n"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = work_dir + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=work_dir,
        env=env,
    )
    try:
        failures = json.loads(proc.stdout.strip() or "[]")
    except json.JSONDecodeError:
        failures = [{"module": "<runner>", "error": (proc.stderr or proc.stdout)[-500:]}]
    issues = [f"import {failure['module']} 失败: {failure['error']}" for failure in failures[:10]]
    return {
        "passed": proc.returncode == 0,
        "checked": len(modules),
        "failures": failures,
        "issues": issues,
    }


def check_pytest_collection(work_dir: str, test_files: list[dict]) -> dict:
    if not test_files:
        return {"passed": True, "skipped": True, "collected": 0, "issues": ["未生成测试文件，跳过 pytest collect"]}
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        capture_output=True,
        text=True,
        timeout=45,
        cwd=work_dir,
    )
    output = f"{proc.stdout}\n{proc.stderr}".strip()
    collected = 0
    match = re.search(r"(\d+)\s+tests?\s+collected", output)
    if not match:
        match = re.search(r"collected\s+(\d+)\s+items?", output)
    if match:
        collected = int(match.group(1))
    passed = proc.returncode == 0 and collected > 0
    issues = []
    if not passed:
        issues.append("pytest collect 未通过或未发现测试")
    return {
        "passed": passed,
        "collected": collected,
        "exit_code": proc.returncode,
        "summary": output[-1200:],
        "issues": issues,
    }


def check_generated_dependencies(imports_list: list[str]) -> dict:
    mapping = dependency_mapping()
    requirements = generate_requirements_txt(imports_list).splitlines()
    requirement_lines = [line for line in requirements if line and not line.startswith("#")]
    unknown = []
    for imp in imports_list:
        pkg = imp.replace("_", "-").lower()
        if imp not in mapping and pkg not in mapping:
            unknown.append(imp)
    warnings = [f"依赖 {name} 使用默认版本约束 >=0.1.0，请人工确认包名和版本" for name in unknown]
    return {
        "passed": True,
        "imports": imports_list,
        "requirements": requirement_lines,
        "unknown": unknown,
        "warnings": warnings,
        "issues": warnings,
    }


def fmt_delivery_self_check_md(result: dict, compact: bool = False) -> str:
    """Format delivery self-check result as Markdown."""
    status = result.get("status", "unknown")
    badge = {"passed": "✅ 通过", "warning": "⚠️ 警告", "failed": "🔴 失败"}.get(status, status)
    import_check = result.get("import_check", {})
    collect = result.get("pytest_collect", {})
    deps = result.get("dependency_check", {})
    lines = [] if compact else ["# 交付前自检报告", ""]
    lines.extend([
        f"**状态**: {badge}",
        "",
        "| 检查项 | 结果 | 摘要 |",
        "|--------|------|------|",
        f"| import 检查 | {'通过' if import_check.get('passed') else '失败'} | checked={import_check.get('checked', 0)}, failures={len(import_check.get('failures', []))} |",
        f"| pytest collect | {'通过' if collect.get('passed') else '失败/跳过'} | collected={collect.get('collected', 0)}, exit_code={collect.get('exit_code', '-')} |",
        f"| 依赖检查 | {'通过' if deps.get('passed') else '失败'} | imports={len(deps.get('imports', []))}, unknown={len(deps.get('unknown', []))} |",
    ])
    issues = result.get("issues", [])
    if issues:
        lines.extend(["", "## 问题清单"])
        for issue in issues[:20]:
            lines.append(f"- {issue}")
    if not compact and collect.get("summary"):
        lines.extend(["", "## pytest collect 输出", "", "```text", collect.get("summary", ""), "```"])
    return "\n".join(lines)

