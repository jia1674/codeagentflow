"""DocPackage node — LLM document generation + ZIP packaging + quality gate."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import time
import zipfile

from app.core.config import get_settings
from app.delivery.formatters import (
    fmt_overview_readme,
    fmt_plan_md,
    fmt_review_md,
    fmt_scan_md,
    split_doc_sections,
)
from app.delivery.inspectors import (
    extract_fastapi_routes,
    extract_imports,
    extract_pydantic_models,
)
from app.delivery.manifests import (
    generate_changelog,
    generate_dockerfile,
    generate_makefile,
    generate_requirements_txt,
)
from app.delivery.package import (
    build_package_manifest,
    fmt_package_verification_md,
    manifest_json,
    should_block_delivery,
    verify_zip_package,
)
from app.delivery.quality import quality_gate
from app.delivery.self_check import (
    fmt_delivery_self_check_md,
    run_delivery_self_check,
)
from app.orchestration.nodes.base import (
    NodeContext,
    check_empty_output,
    execute_agent_with_retry,
    error_result,
)
from app.orchestration.state import CorrectionRecord, GlobalState
from app.runners.formatters import fmt_code, fmt_plan, fmt_review, fmt_scan

logger = logging.getLogger(__name__)
NODE_NAME = "doc_package"


async def node_doc_package(nctx: NodeContext, state: GlobalState) -> dict:
    """Generate documentation via LLM then package all deliverables into a versioned zip archive."""
    if state.error:
        return {"current_stage": "completed", "completed": True}
    t0 = time.time()
    try:
        agent = nctx.agents["doc_gen_agent"]
        task_id = state.task_id

        # ── AST-based hard facts extraction ──
        code_files = (state.code_dev_output or {}).get("files", [])
        imports_list = extract_imports(code_files)
        ast_routes = extract_fastapi_routes(code_files)
        pydantic_models = extract_pydantic_models(code_files)
        version = max(1, len(state.correction_history) + 1)

        # ── Phase 1: LLM document generation ──
        err, doc_output = await _generate_documentation(
            agent, state, ast_routes, pydantic_models, imports_list,
        )
        if err:
            return err

        # ── Phase 2: Delivery self-check + quality gate ──
        test_files = (state.unit_test_output or {}).get("tests", [])
        delivery_self_check, quality_report, quality_score = await _run_quality_checks(
            code_files, test_files, imports_list, doc_output, ast_routes, state,
        )

        # ── Phase 3: Build ZIP package with initial manifest ──
        initial_zip_bytes, manifest_path, package_files = _build_initial_zip(
            state, task_id, version, code_files, doc_output, imports_list,
            quality_report, delivery_self_check, quality_score,
        )

        # ── Phase 4: Verify + rewrite manifest with final metadata ──
        zip_buf, package_manifest, package_verification = await _finalize_package(
            initial_zip_bytes, manifest_path, package_files,
            state, version, task_id, imports_list, quality_score,
            delivery_self_check,
        )

        # ── Phase 5: Quality gate check ──
        delivery_mode = get_settings().delivery.quality_mode.lower()
        if should_block_delivery(delivery_mode, delivery_self_check, package_verification):
            return _block_delivery(
                doc_output, delivery_self_check, package_manifest,
                package_verification, quality_score,
            )

        # ── Phase 6: Export to disk + RAG index ──
        zip_path = _export_to_disk(task_id, version, zip_buf)
        if nctx.on_rag_index:
            await nctx.on_rag_index(task_id, code_files, quality_score)

        return {
            "doc_gen_output": doc_output,
            "delivery_self_check": delivery_self_check,
            "package_manifest": package_manifest,
            "package_verification": package_verification,
            "package_zip_path": zip_path,
            "package_version": version,
            "quality_score": quality_score,
            "current_stage": "completed",
            "completed": True,
            "correction_active": False,
            "node_timings": {**state.node_timings, NODE_NAME: round(time.time() - t0, 3)},
        }
    except Exception as exc:
        return error_result(exc, NODE_NAME)


# ── Phase 1: Document generation ──

async def _generate_documentation(
    agent, state: GlobalState, ast_routes: list, pydantic_models: list,
    imports_list: list[str],
) -> tuple[dict | None, dict]:
    """Build prompt from all pipeline outputs and call the doc_gen LLM."""
    prompt_parts = [f"## 任务需求\n{state.requirement}"]
    if state.planning_output:
        prompt_parts.append(f"## 规划文档\n{fmt_plan(state)}")
    if state.code_dev_output:
        prompt_parts.append(f"## 生成的代码\n{fmt_code(state)}")
    if state.unit_test_output:
        tests = state.unit_test_output.get("tests", [])
        coverage = state.unit_test_output.get("coverage_estimate", "N/A")
        prompt_parts.append(f"## 测试（覆盖率 {coverage}）\n共 {len(tests)} 个测试文件")
    if state.static_scan_output:
        prompt_parts.append(f"## 安全扫描结果\n{fmt_scan(state)}")
    if state.code_review_output:
        prompt_parts.append(f"## 代码评审\n{fmt_review(state)}")

    if ast_routes:
        routes_text = "\n".join(
            f"- {r['method']} {r['path']} → {r['handler']} (file: {r['file']})"
            for r in ast_routes
        )
        prompt_parts.append(
            f"## [硬事实] AST 提取的 API 端点清单（文档必须覆盖所有端点，不得遗漏）\n{routes_text}"
        )
    if pydantic_models:
        models_text = "\n".join(
            f"- {m['name']} (file: {m['file']}): fields={m['fields']}"
            for m in pydantic_models
        )
        prompt_parts.append(f"## [硬事实] AST 提取的数据模型\n{models_text}")
    if imports_list:
        prompt_parts.append(f"## [硬事实] 代码导入的第三方库\n{', '.join(imports_list)}")

    if state.correction_history:
        changelog_entries = []
        for r in state.correction_history:
            rec = r if isinstance(r, CorrectionRecord) else CorrectionRecord(**r)
            changelog_entries.append(
                f"- v{rec.round_index + 1}: {rec.input_text[:100]} ({rec.timestamp})"
            )
        prompt_parts.append(f"## 变更历史（写入 CHANGELOG）\n" + "\n".join(changelog_entries))

    prompt = "\n\n".join(prompt_parts)
    output = await execute_agent_with_retry(
        agent, state.task_id, state.requirement, prompt, NODE_NAME,
    )
    if err := check_empty_output(output.raw_json, "doc_gen_agent"):
        return err, {}
    return None, output.raw_json


# ── Phase 2: Quality checks ──

async def _run_quality_checks(
    code_files: list, test_files: list, imports_list: list[str],
    doc_output: dict, ast_routes: list, state: GlobalState,
) -> tuple[dict, str, int]:
    """Run delivery self-check and quality gate scoring."""
    delivery_self_check = await asyncio.to_thread(
        run_delivery_self_check, code_files, test_files, imports_list,
    )
    quality_report, quality_score = quality_gate(
        doc_output, imports_list, ast_routes, state, delivery_self_check,
    )
    return delivery_self_check, quality_report, quality_score


# ── Phase 3: ZIP construction ──

def _build_initial_zip(
    state: GlobalState, task_id: str, version: int, code_files: list,
    doc_output: dict, imports_list: list[str],
    quality_report: str, delivery_self_check: dict, quality_score: int,
) -> tuple[bytes, str, list[str]]:
    """Build the initial ZIP buffer with all deliverables and a pending manifest."""
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if state.planning_output:
            zf.writestr(
                f"{task_id}/v{version}/docs/01_planning.md",
                fmt_plan_md(state.planning_output),
            )
        if state.code_dev_output:
            for f in code_files:
                path = f.get("path", "untitled.py")
                zf.writestr(f"{task_id}/v{version}/code/{path}", f.get("content", ""))
        if state.unit_test_output:
            for t in state.unit_test_output.get("tests", []):
                path = t.get("path", "test_untitled.py")
                zf.writestr(f"{task_id}/v{version}/tests/{path}", t.get("content", ""))
            zf.writestr(
                f"{task_id}/v{version}/tests/coverage_report.txt",
                f"预估覆盖率: {state.unit_test_output.get('coverage_estimate', 0):.0%}",
            )
        if state.static_scan_output:
            zf.writestr(
                f"{task_id}/v{version}/reports/scan_report.md",
                fmt_scan_md(state.static_scan_output),
            )
        if state.code_review_output:
            zf.writestr(
                f"{task_id}/v{version}/reports/review_report.md",
                fmt_review_md(state.code_review_output),
            )
        if doc_output:
            readme_content, api_content, advanced_content = split_doc_sections(doc_output)
            if readme_content:
                zf.writestr(f"{task_id}/v{version}/README.md", readme_content)
            if api_content:
                zf.writestr(f"{task_id}/v{version}/docs/API.md", api_content)
            if advanced_content:
                zf.writestr(f"{task_id}/v{version}/docs/ADVANCED.md", advanced_content)
        if state.arbitration_report:
            zf.writestr(
                f"{task_id}/v{version}/reports/arbitration.json",
                json.dumps(state.arbitration_report, indent=2, ensure_ascii=False),
            )
        zf.writestr(
            f"{task_id}/v{version}/requirements.txt",
            generate_requirements_txt(imports_list),
        )
        zf.writestr(f"{task_id}/v{version}/Makefile", generate_makefile(state))
        zf.writestr(f"{task_id}/v{version}/Dockerfile", generate_dockerfile(state, imports_list))
        zf.writestr(f"{task_id}/v{version}/reports/quality_report.md", quality_report)
        zf.writestr(
            f"{task_id}/v{version}/reports/delivery_self_check.md",
            fmt_delivery_self_check_md(delivery_self_check),
        )
        zf.writestr(
            f"{task_id}/v{version}/OVERVIEW.md",
            fmt_overview_readme(state, version, quality_report),
        )
        if state.correction_history:
            zf.writestr(
                f"{task_id}/v{version}/CHANGELOG.md",
                generate_changelog(state, CorrectionRecord),
            )

        manifest_path = f"{task_id}/v{version}/manifest.json"
        package_files = zf.namelist() + [manifest_path]
        pending_manifest = build_package_manifest(
            state=state, version=version, package_files=package_files,
            imports_list=imports_list, quality_score=quality_score,
            delivery_self_check=delivery_self_check,
            package_verification={"status": "pending"},
        )
        zf.writestr(manifest_path, manifest_json(pending_manifest))

    return zip_buf.getvalue(), manifest_path, package_files


# ── Phase 4: Verification + manifest rewrite ──

async def _finalize_package(
    initial_zip_bytes: bytes, manifest_path: str, package_files: list[str],
    state: GlobalState, version: int, task_id: str, imports_list: list[str],
    quality_score: int, delivery_self_check: dict,
) -> tuple[io.BytesIO, dict, dict]:
    """Verify the ZIP then rewrite it with the final manifest and verification report."""
    package_verification = await asyncio.to_thread(
        verify_zip_package, initial_zip_bytes, f"{task_id}/v{version}",
    )
    post_verify_path = f"{task_id}/v{version}/reports/post_package_verification.md"
    final_package_files = sorted(set(package_files + [post_verify_path]))
    package_manifest = build_package_manifest(
        state=state, version=version, package_files=final_package_files,
        imports_list=imports_list, quality_score=quality_score,
        delivery_self_check=delivery_self_check,
        package_verification=package_verification,
    )

    final_buf = io.BytesIO()
    with zipfile.ZipFile(final_buf, "w", zipfile.ZIP_DEFLATED) as final_zf:
        with zipfile.ZipFile(io.BytesIO(initial_zip_bytes), "r") as source_zf:
            for item in source_zf.infolist():
                if item.filename == manifest_path:
                    continue
                final_zf.writestr(item, source_zf.read(item.filename))
        final_zf.writestr(manifest_path, manifest_json(package_manifest))
        final_zf.writestr(post_verify_path, fmt_package_verification_md(package_verification))

    return final_buf, package_manifest, package_verification


# ── Phase 5: Quality gate ──

def _block_delivery(
    doc_output: dict, delivery_self_check: dict, package_manifest: dict,
    package_verification: dict, quality_score: int,
) -> dict:
    """Return an error dict when the quality gate blocks delivery."""
    err = error_result(
        RuntimeError(
            "交付质量门阻断："
            f"self_check={delivery_self_check.get('status')}, "
            f"post_package={package_verification.get('status')}"
        ),
        NODE_NAME,
    )
    err.update({
        "doc_gen_output": doc_output,
        "delivery_self_check": delivery_self_check,
        "package_manifest": package_manifest,
        "package_verification": package_verification,
        "quality_score": quality_score,
    })
    return err


# ── Phase 6: Disk export ──

def _export_to_disk(task_id: str, version: int, zip_buf: io.BytesIO) -> str:
    """Write the final ZIP to disk and clean up older versions."""
    safe_tid = os.path.basename(task_id)
    export_dir = os.path.join(os.getcwd(), "exports", safe_tid, f"v{version}")
    os.makedirs(export_dir, exist_ok=True)
    zip_path = os.path.join(os.getcwd(), "exports", f"{safe_tid}_v{version}.zip")
    with open(zip_path, "wb") as f:
        f.write(zip_buf.getvalue())
    latest_path = os.path.join(os.getcwd(), "exports", f"{safe_tid}.zip")
    with open(latest_path, "wb") as f:
        f.write(zip_buf.getvalue())

    # Clean up older version exports (keep only current and previous)
    try:
        exports_root = os.path.join(os.getcwd(), "exports")
        for entry in os.listdir(exports_root):
            prefix = f"{safe_tid}_v"
            if entry.startswith(prefix) and entry.endswith(".zip"):
                try:
                    v = int(entry[len(prefix):-4])
                    if v < version - 1:
                        os.remove(os.path.join(exports_root, entry))
                except ValueError:
                    pass
    except Exception:
        logger.warning("Failed to clean old exports for %s", safe_tid, exc_info=True)

    return zip_path
