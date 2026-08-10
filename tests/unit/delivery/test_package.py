from __future__ import annotations

import io
import zipfile

from app.delivery.package import (
    build_package_manifest,
    should_block_delivery,
    verify_zip_package,
)
from app.orchestration.state import GlobalState


def _valid_zip_bytes(root: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{root}/OVERVIEW.md", "overview")
        zf.writestr(f"{root}/requirements.txt", "")
        zf.writestr(f"{root}/Makefile", "test:\n\tpytest tests -q\n")
        zf.writestr(f"{root}/Dockerfile", "FROM python:3.11-slim\n")
        zf.writestr(f"{root}/manifest.json", "{}")
        zf.writestr(f"{root}/reports/quality_report.md", "quality")
        zf.writestr(f"{root}/reports/delivery_self_check.md", "self check")
        zf.writestr(f"{root}/code/app/math_utils.py", "def add(a, b):\n    return a + b\n")
        zf.writestr(f"{root}/tests/test_math_utils.py", "from app.math_utils import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    return buf.getvalue()


def test_verify_zip_package_passes_for_valid_artifact():
    result = verify_zip_package(_valid_zip_bytes("task/v1"), "task/v1")
    assert result["status"] == "passed"
    assert result["structure_check"]["passed"] is True
    assert result["compile_check"]["passed"] is True
    assert result["pytest_collect"]["passed"] is True


def test_verify_zip_package_reports_missing_manifest():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("task/v1/OVERVIEW.md", "overview")
    result = verify_zip_package(buf.getvalue(), "task/v1")
    assert result["status"] == "failed"
    assert any("manifest.json" in issue for issue in result["issues"])


def test_build_package_manifest_summarizes_delivery():
    state = GlobalState(
        task_id="task",
        requirement="Build API",
        code_dev_output={"files": [{"path": "app/main.py", "content": "print('ok')"}]},
        unit_test_output={"tests": [{"path": "tests/test_main.py", "content": "def test_x(): assert True"}]},
        agent_confidences={"doc_package_agent": 0.9},
    )
    manifest = build_package_manifest(
        state=state,
        version=2,
        package_files=["task/v2/code/app/main.py", "task/v2/reports/quality_report.md"],
        imports_list=["fastapi"],
        quality_score=88,
        delivery_self_check={"status": "passed"},
        package_verification={"status": "passed"},
    )
    assert manifest["task_id"] == "task"
    assert manifest["version"] == 2
    assert manifest["quality_score"] == 88
    assert manifest["file_counts"]["code"] == 1
    assert manifest["dependencies"] == ["fastapi"]


def test_quality_mode_blocks_only_on_failed_checks():
    assert should_block_delivery("warn", {"status": "failed"}, {"status": "passed"}) is False
    assert should_block_delivery("block", {"status": "failed"}, {"status": "passed"}) is True
    assert should_block_delivery("block", {"status": "warning"}, {"status": "passed"}) is False
    assert should_block_delivery("block", {"status": "passed"}, {"status": "failed"}) is True
