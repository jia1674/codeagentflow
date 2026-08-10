"""Task ID lookup form — shared between task_monitor and delivery_view."""

from __future__ import annotations

import streamlit as st


def render(button_label: str = "🔍 查询", *, key_prefix: str = "lookup") -> tuple[bool, str]:
    """Render a task ID lookup form inside a card.

    Pre-fills from ``st.session_state.current_task_id`` for context
    preservation across pages.

    Args:
        button_label: Text for the submit button.
        key_prefix: Unique prefix to avoid widget-key collisions when
                    multiple lookups exist on one page.

    Returns:
        ``(submitted, task_id)`` — *submitted* is True when the user clicks
        the button, *task_id* is the current text input value (may be empty).
    """
    with st.form(f"{key_prefix}_form", clear_on_submit=False):
        st.markdown('<div class="card">', unsafe_allow_html=True)
        cm1, cm2 = st.columns([4, 1])
        with cm1:
            tid = st.text_input(
                "任务 ID",
                value=st.session_state.get("current_task_id") or "",
                key=f"{key_prefix}_tid",
                placeholder="输入任务 ID 查看状态...",
                label_visibility="collapsed",
            )
        with cm2:
            submitted = st.form_submit_button(button_label, type="primary", use_container_width=True)
        st.markdown('</div>', unsafe_allow_html=True)
    return submitted, tid
