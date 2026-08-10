"""Unit tests for app.delivery.self_check — formatting helpers.

Tests for non-subprocess functions: write_generated_files, fmt_delivery_self_check_md.
The subprocess-calling functions (check_generated_imports, run_delivery_self_check,
check_pytest_collection, check_generated_dependencies) are covered by integration tests.
"""

from __future__ import annotations

import os
import tempfile

from app.delivery.self_check import (
    check_generated_dependencies,
    fmt_delivery_self_check_md,
    write_generated_files,
)


class TestWriteGeneratedFiles:
    def test_writes_files_to_work_dir(self):
        files = [
            {"path": "app/main.py", "content": "def main():\n    pass\n"},
            {"path": "tests/test_main.py", "content": "def test_main():\n    assert True\n"},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            written = write_generated_files(tmpdir, files, "untitled.py")
            assert len(written) == 2
            assert all(p.startswith(os.path.abspath(tmpdir)) for p in written)
            assert os.path.exists(os.path.join(tmpdir, "app", "main.py"))
            assert os.path.exists(os.path.join(tmpdir, "tests", "test_main.py"))

    def test_uses_default_name_when_path_missing(self):
        files = [{"content": "print('hello')\n"}]
        with tempfile.TemporaryDirectory() as tmpdir:
            written = write_generated_files(tmpdir, files, "untitled.py")
            assert len(written) == 1
            assert os.path.basename(written[0]) == "untitled.py"

    def test_prevents_path_traversal(self):
        """Files with .. in path should not escape work_dir."""
        files = [{"path": "../../etc/passwd", "content": "evil"}]
        with tempfile.TemporaryDirectory() as tmpdir:
            written = write_generated_files(tmpdir, files, "untitled.py")
            # The resolved path would be outside tmpdir → skipped
            assert len(written) == 0

    def test_empty_files_list(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            written = write_generated_files(tmpdir, [], "default.py")
            assert written == []

    def test_creates_parent_directories(self):
        files = [{"path": "deep/nested/pkg/module.py", "content": "x = 1\n"}]
        with tempfile.TemporaryDirectory() as tmpdir:
            written = write_generated_files(tmpdir, files, "untitled.py")
            assert len(written) == 1
            assert os.path.exists(os.path.join(tmpdir, "deep", "nested", "pkg", "module.py"))


class TestFmtDeliverySelfCheckMd:
    def test_passed_badge(self):
        result = {"status": "passed", "import_check": {}, "pytest_collect": {}, "dependency_check": {}}
        md = fmt_delivery_self_check_md(result, compact=True)
        assert "✅ 通过" in md
        assert "import 检查" in md
        assert "pytest collect" in md
        assert "依赖检查" in md

    def test_warning_badge(self):
        result = {"status": "warning", "import_check": {}, "pytest_collect": {}, "dependency_check": {}}
        md = fmt_delivery_self_check_md(result, compact=True)
        assert "⚠️ 警告" in md

    def test_failed_badge(self):
        result = {"status": "failed", "import_check": {}, "pytest_collect": {}, "dependency_check": {}}
        md = fmt_delivery_self_check_md(result, compact=True)
        assert "🔴 失败" in md

    def test_unknown_badge_fallback(self):
        result = {"status": "weird", "import_check": {}, "pytest_collect": {}, "dependency_check": {}}
        md = fmt_delivery_self_check_md(result, compact=True)
        assert "weird" in md

    def test_includes_issues(self):
        result = {
            "status": "failed",
            "import_check": {},
            "pytest_collect": {},
            "dependency_check": {},
            "issues": ["import app.main 失败: ModuleNotFoundError"],
        }
        md = fmt_delivery_self_check_md(result, compact=True)
        assert "问题清单" in md
        assert "ModuleNotFoundError" in md

    def test_truncates_issues_at_20(self):
        result = {
            "status": "warning",
            "import_check": {},
            "pytest_collect": {},
            "dependency_check": {},
            "issues": [f"issue {i}" for i in range(25)],
        }
        md = fmt_delivery_self_check_md(result, compact=True)
        # Only first 20 issues should appear
        assert "issue 19" in md
        assert "issue 20" not in md

    def test_non_compact_includes_header(self):
        result = {"status": "passed", "import_check": {}, "pytest_collect": {}, "dependency_check": {}}
        md = fmt_delivery_self_check_md(result, compact=False)
        assert "# 交付前自检报告" in md

    def test_compact_skips_header(self):
        result = {"status": "passed", "import_check": {}, "pytest_collect": {}, "dependency_check": {}}
        md = fmt_delivery_self_check_md(result, compact=True)
        assert "# 交付前自检报告" not in md

    def test_includes_collect_summary_when_non_compact(self):
        result = {
            "status": "passed",
            "import_check": {},
            "pytest_collect": {"summary": "42 tests collected", "collected": 42},
            "dependency_check": {},
        }
        md = fmt_delivery_self_check_md(result, compact=False)
        assert "42 tests collected" in md

    def test_compact_skips_collect_summary(self):
        result = {
            "status": "passed",
            "import_check": {},
            "pytest_collect": {"summary": "42 tests collected", "collected": 42},
            "dependency_check": {},
        }
        md = fmt_delivery_self_check_md(result, compact=True)
        assert "42 tests collected" not in md


class TestCheckGeneratedDependencies:
    def test_known_dependency_no_warnings(self):
        """Standard library packages should be handled gracefully."""
        result = check_generated_dependencies([])
        assert result["passed"] is True
        assert result["imports"] == []
        assert result["unknown"] == []

    def test_unknown_dependency_triggers_warning(self):
        result = check_generated_dependencies(["some_obscure_pkg_xyz"])
        assert "some_obscure_pkg_xyz" in result["unknown"]
        assert len(result["warnings"]) == 1
        # Unknown deps generate warnings → issues
        assert len(result["issues"]) == 1

    def test_requirements_format(self):
        result = check_generated_dependencies(["fastapi", "pydantic"])
        assert len(result["requirements"]) > 0
        # Each import should produce a requirement line (or be unknown)
        assert result["passed"] is True
