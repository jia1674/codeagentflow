"""Safe JSON rendering — prevents browser freeze from large payloads."""

from __future__ import annotations

import json as _json

import streamlit as st


def render(data: dict | list | str, max_str_len: int = 8000):
    """Render JSON safely — truncates large payloads to avoid browser freeze.

    Extracted from duplicated ``_safe_json()`` helpers in:
      - ``task_monitor.py`` (was lines 16-22)
      - ``delivery_view.py`` (was lines 21-27)
    """
    if not isinstance(data, (dict, list, str)):
        data = str(data)
    try:
        text = _json.dumps(data, ensure_ascii=False, indent=2, default=str)
    except (TypeError, ValueError):
        text = _json.dumps({"error": "unserializable object"}, ensure_ascii=False, indent=2)
    if len(text) > max_str_len:
        text = text[:max_str_len] + f"\n\n... (输出截断于 {max_str_len} 字符，完整数据请通过 API 获取)"
    st.code(text, language="json")
