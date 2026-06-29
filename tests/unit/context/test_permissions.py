from __future__ import annotations

from app.context.permissions import ContextPermissions


class TestContextPermissions:
    def test_default_rw_roles(self):
        pm = ContextPermissions()
        for role in ["planning_agent", "code_dev_agent", "arbitration_agent"]:
            assert pm.can_read(role, "layer_short")
            assert pm.can_write(role, "layer_instant")

    def test_default_ro_roles(self):
        pm = ContextPermissions()
        for role in ["unit_test_agent", "static_scan_agent", "code_review_agent", "doc_gen_agent"]:
            assert not pm.can_read(role, "layer_instant")
            assert pm.can_write(role, "layer_instant")
            assert pm.can_read(role, "layer_short")

    def test_all_read_long_global(self):
        pm = ContextPermissions()
        for role in pm.DEFAULT_PERMISSIONS:
            assert pm.can_read(role, "layer_long")
            assert pm.can_read(role, "layer_global")

    def test_no_write_long_global(self):
        pm = ContextPermissions()
        for role in pm.DEFAULT_PERMISSIONS:
            assert not pm.can_write(role, "layer_long")
            assert not pm.can_write(role, "layer_global")

    def test_validate_pass(self):
        pm = ContextPermissions()
        assert pm.validate("code_dev_agent", "layer_short", "read") is True
        assert pm.validate("code_dev_agent", "layer_instant", "write") is True

    def test_validate_block(self):
        pm = ContextPermissions()
        assert pm.validate("unit_test_agent", "layer_instant", "read") is False
        assert pm.validate("doc_gen_agent", "layer_short", "write") is False

    def test_unknown_agent(self):
        pm = ContextPermissions()
        assert pm.can_read("unknown_agent", "layer_global") is False

    def test_update_agent(self):
        pm = ContextPermissions()
        pm.update_agent("new_agent", {
            "layer_instant": "read_write",
            "layer_short": "read",
            "layer_long": "read",
            "layer_global": "read",
        })
        assert pm.can_write("new_agent", "layer_instant")

    def test_to_dict(self):
        pm = ContextPermissions()
        d = pm.to_dict()
        assert "planning_agent" in d
        assert d["planning_agent"]["layer_instant"] == "read_write"
