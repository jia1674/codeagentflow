"""Task creation page — requirement input, mock/LLM config, runtime monitoring, HITL."""

from __future__ import annotations

import html
import time
from datetime import datetime

import streamlit as st

from frontend.assets.design import (
    C_GRAY,
    C_PRIMARY,
    C_PRIMARY_LIGHT,
    C_SUCCESS,
    C_WARNING,
    FIX_TYPE_LABELS,
    PIPELINE_NODES,
    PROVIDER_ICONS,
    SCOPE_LABELS,
)
from frontend.components import charts, dag, error_banner
from frontend.components.shared.page_hero import render as page_hero
from frontend.components.shared.stat_card import render as stat_card
from frontend.components.shared.status_banner import TaskStatus, render as status_banner
from frontend.utils.api import api_call, download_package_bytes, load_model_registry, refresh_live_state
from frontend.utils.auto_refresh import run as auto_refresh
from frontend.utils.session import reset_task_state
from frontend.utils.ws import sse_clear


def _severity_badge(level: str) -> str:
    if level in ("heavy", "high"):
        return "badge badge-high"
    if level == "mild":
        return "badge badge-mid"
    return "badge badge-low"


def _handle_resume(tid: str, state: dict, payload: dict, success_msg: str) -> None:
    """Submit a resume/correction request and update session state.

    Handles the shared logic between "提交修正" and "确认通过" buttons:
    API call → state update → SSE clear → rerun.  On failure, shows error
    inline and does *not* rerun.
    """
    from frontend.utils.api import merge_state

    sc, resume_data = api_call("POST", f"/api/agent/resume/{tid}", **payload)
    if sc == 200:
        st.session_state._correction_submitted = True
        st.session_state._correction_submitted_at_fix = state.get("fix_count", 0)
        if resume_data.get("completed"):
            sc_full, full = api_call("GET", f"/api/agent/state/{tid}")
            if sc_full == 200:
                resume_data = merge_state(resume_data, full)
        st.session_state.run_result = resume_data
        st.session_state.live_state = resume_data
        sse_clear(tid)
        st.success(success_msg)
        st.rerun()
    else:
        st.error(f"恢复失败: {resume_data.get('detail', '')}")


def _render_clarify_panel(tid: str, state: dict) -> None:
    """Render the clarification question/answer UI when the pipeline pauses for clarification."""
    st.markdown('<div class="hitl-panel">', unsafe_allow_html=True)
    st.markdown("### 💬 需求澄清")

    questions = state.get("clarification_questions") or []
    if questions:
        st.markdown("**请回答以下问题以帮助 Agent 更准确地理解需求：**")
        for i, q in enumerate(questions, 1):
            st.markdown(f"{i}. {q}")
    else:
        st.markdown("**请补充更多需求细节以帮助 Agent 准确理解：**")

    clarify_submitted = st.session_state.get("_clarify_submitted", False)
    clarify_answers = st.text_area(
        "你的回答",
        placeholder="逐条回答上述问题，或描述你的具体需求细节…",
        key="clarify_input_box",
        height=120,
        disabled=clarify_submitted,
    )

    cb_cl1, cb_cl2 = st.columns(2)
    with cb_cl1:
        if st.button("📤 提交答案", type="primary", disabled=clarify_submitted, use_container_width=True):
            if not clarify_answers.strip():
                st.warning("⚠️ 请先输入你的回答再提交")
                st.stop()
            sc3, clarify_data = api_call("POST", f"/api/agent/clarify/{tid}",
                answers=clarify_answers)
            if sc3 == 200:
                st.session_state._clarify_submitted = True
                st.session_state.live_state = clarify_data
                st.success("答案已提交，流水线继续执行…")
                st.rerun()
            else:
                st.error(f"提交失败: {clarify_data.get('detail', '')}")
    with cb_cl2:
        if st.button("⏭️ 跳过，使用默认值", disabled=clarify_submitted, use_container_width=True):
            sc3, clarify_data = api_call("POST", f"/api/agent/clarify/{tid}",
                confirmed=True)
            if sc3 == 200:
                st.session_state._clarify_submitted = True
                st.session_state.live_state = clarify_data
                st.success("已跳过澄清，流水线继续执行…")
                st.rerun()
            else:
                st.error(f"提交失败: {clarify_data.get('detail', '')}")

    st.markdown('</div>', unsafe_allow_html=True)


def _render_hitl_panel(tid: str, state: dict) -> None:
    """Render the human-in-the-loop correction form with conflict evidence."""
    st.markdown('<div class="hitl-panel">', unsafe_allow_html=True)
    st.markdown("### ✋ 人工修正介入")

    report = state.get("arbitration_report") or {}
    if report:
        level = report.get("level", "?")
        sev = report.get("total_severity", "?")
        next_action = report.get("next_action", "?")
        st.markdown(
            f'<span class="{_severity_badge(level)}">{html.escape(level.upper())}</span> '
            f'<span style="margin-left:8px;color:{C_GRAY};">严重度: {html.escape(str(sev))}</span> '
            f'<span style="margin-left:8px;color:{C_GRAY};">建议: {html.escape(str(next_action))}</span>',
            unsafe_allow_html=True,
        )

        conflicts = report.get("conflicts", [])
        if conflicts:
            st.markdown("**检测到的冲突**")
            for c in conflicts:
                ctype = c.get("type", "unknown")
                sev_val = c.get("severity", "?")
                detail = c.get("detail", "")
                evidence = c.get("evidence", {})
                wscore = c.get("weighted_score", 0)

                evidence_html = ""
                must_fix = evidence.get("must_fix", [])
                if must_fix:
                    items = "".join(
                        f'<div style="margin:2px 0;padding:4px 8px;background:#fff0f0;border-radius:4px;">'
                        f'<b>{html.escape(str(m.get("file", "")))}</b>: {html.escape(str(m.get("reason", "")))}</div>'
                        for m in must_fix[:8]
                    )
                    evidence_html += f'<div style="margin-top:6px;font-size:12px;">{items}</div>'

                scan_issues = evidence.get("issues", []) or evidence.get("scan_issues", [])
                if scan_issues:
                    rows = "".join(
                        f'<tr><td style="padding:2px 6px;font-family:monospace;font-size:11px;">{html.escape(str(i.get("file","")))}</td>'
                        f'<td style="padding:2px 6px;font-family:monospace;font-size:11px;">{html.escape(str(i.get("line","")))}</td>'
                        f'<td style="padding:2px 6px;font-size:11px;">{html.escape(str(i.get("rule","")))}</td>'
                        f'<td style="padding:2px 6px;font-size:11px;">{html.escape(str(i.get("message",""))[:80])}</td></tr>'
                        for i in scan_issues[:8]
                    )
                    evidence_html += (
                        '<table style="margin-top:6px;width:100%;border-collapse:collapse;font-size:12px;">'
                        '<tr style="background:#1a1a2e;color:#ccc;"><th>文件</th><th>行</th><th>规则</th><th>问题</th></tr>'
                        f'{rows}</table>'
                    )

                coverage = evidence.get("coverage_estimate")
                if coverage is not None:
                    pct = f"<b>{coverage:.0%}</b>"
                    color = "#ff4d4f" if coverage < 0.6 else "#faad14"
                    evidence_html += f'<div style="margin-top:4px;font-size:13px;">覆盖率: <span style="color:{color};">{pct}</span>（阈值 60%）</div>'

                sandbox_err = evidence.get("sandbox_error")
                if sandbox_err:
                    evidence_html += (
                        f'<div style="margin-top:4px;padding:6px 8px;background:#1a1a2e;border-radius:4px;'
                        f'font-family:monospace;font-size:11px;color:#ff7875;">{html.escape(str(sandbox_err)[:200])}</div>'
                    )

                high_count = evidence.get("high_count")
                if high_count and not scan_issues:
                    evidence_html += f'<div style="margin-top:4px;font-size:13px;">高危问题数: <b>{high_count}</b></div>'

                st.markdown(f"""
                <div class="conflict-item">
                    <b>{html.escape(str(ctype))}</b> &nbsp;
                    <span class="badge badge-high">严重度 {html.escape(str(sev_val))}</span>
                    <span style="margin-left:6px;font-size:11px;color:{C_GRAY};">权重分 {wscore:.3f}</span>
                    <div style="margin-top:4px; color:{C_GRAY}; font-size:13px;">{html.escape(str(detail))}</div>
                    {evidence_html}
                </div>
                """, unsafe_allow_html=True)

    suggested_fix = report.get("suggested_fix", "")
    if suggested_fix:
        st.markdown(f"""<div style="margin-top:8px;padding:8px 12px;background:#e6f7ff;border-left:3px solid #1890ff;border-radius:4px;font-size:13px;">
        💡 <b>AI 修复建议</b><br/>{html.escape(suggested_fix)}</div>""", unsafe_allow_html=True)

    # Structured correction form
    cft1, cft2 = st.columns(2)
    with cft1:
        fix_type = st.selectbox(
            "修正类型", options=list(FIX_TYPE_LABELS.keys()),
            format_func=lambda x: FIX_TYPE_LABELS.get(x, x), key="fix_type_select",
        )
    with cft2:
        fix_scope = st.selectbox(
            "修正范围", options=["full", "test_only", "doc_only", "config"],
            format_func=lambda x: SCOPE_LABELS.get(x, x), key="fix_scope_select",
        )

    # Prefill correction textarea ONCE per HITL round
    if "correction_input_init" not in st.session_state and suggested_fix:
        st.session_state["correction_input_init"] = True
        human_input = st.text_area(
            "输入修正指令（如需修正后重新测试）",
            placeholder="例如：修复 SQL 注入漏洞，补充参数校验，添加单元测试覆盖边界条件...",
            key="correction_input_box",
            value=suggested_fix,
        )
    else:
        human_input = st.text_area(
            "输入修正指令（如需修正后重新测试）",
            placeholder="例如：修复 SQL 注入漏洞，补充参数校验，添加单元测试覆盖边界条件...",
            key="correction_input_box",
        )

    submitted = st.session_state.get("_correction_submitted", False)
    # Auto-reset submitted flag when a new HITL round starts (fix_count changed)
    if submitted:
        last_fix = st.session_state.get("_correction_submitted_at_fix", -1)
        current_fix = state.get("fix_count", 0)
        if current_fix != last_fix:
            st.session_state._correction_submitted = False
            submitted = False
    cb1, cb2 = st.columns(2)
    with cb1:
        if st.button("🔧 提交修正并重新测试", type="primary", disabled=submitted, use_container_width=True):
            _handle_resume(tid, state,
                dict(correction_input=human_input, fix_type=fix_type, fix_scope=fix_scope),
                f"修正指令已提交（{SCOPE_LABELS.get(fix_scope, fix_scope)}），流水线继续执行...")
    with cb2:
        if st.button("✅ 确认通过，生成交付物", type="primary", disabled=submitted, use_container_width=True):
            _handle_resume(tid, state,
                dict(correction_input="确认通过", confirmed=True,
                     fix_type=fix_type, fix_scope=fix_scope),
                "已确认通过，流水线输出交付物...")

    st.markdown('</div>', unsafe_allow_html=True)


def _render_completed_summary(result: dict) -> None:
    """Render execution summary after pipeline completes — timing chart + agent confidences."""
    if not (result.get("completed") or result.get("status") == "completed" or result.get("current_stage") == "completed"):
        return

    st.markdown('<div class="section-title">📋 执行摘要</div>', unsafe_allow_html=True)

    timings = result.get("node_timings", {})
    if timings:
        fig = charts.timing_bar(timings)
        if fig:
            st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

    confs = result.get("agent_confidences", {})
    if confs:
        st.markdown('<div class="section-title">🎯 Agent 置信度</div>', unsafe_allow_html=True)
        conf_items = list(confs.items())
        COLS_PER_ROW = 6
        for row_start in range(0, len(conf_items), COLS_PER_ROW):
            row_items = conf_items[row_start:row_start + COLS_PER_ROW]
            cols = st.columns(len(row_items))
            for col_i, (role, val) in enumerate(row_items):
                with cols[col_i]:
                    color = C_SUCCESS if val >= 0.7 else C_WARNING if val >= 0.5 else "#ef4444"
                    st.markdown(f"""
                    <div class="kpi-card" style="padding:16px;">
                        <div style="font-size:11px; color:var(--color-text-secondary); margin-bottom:4px;">{charts.role_short(role)}</div>
                        <div style="font-size:28px; font-weight:700; color:{color};">{val:.2f}</div>
                    </div>
                    """, unsafe_allow_html=True)


def render():
    # ── Hero ──
    page_hero("创建研发任务",
              "输入业务需求，8 个 AI Agent 自动协同完成：规划 → 编码 → 单测 → 扫描 ‖ 评审 → 仲裁 → 修正 → 交付",
              "🚀")

    # Responsive layout: side-by-side when idle, single-column when running
    if st.session_state.running and st.session_state.current_task_id:
        col_form = st.container()
        col_config = st.container()
    else:
        col_form, col_config = st.columns([3, 2])

    # ── Input section ──
    with col_form:
        st.markdown('<div class="card">', unsafe_allow_html=True)
        st.markdown('<div class="card-header">📝 业务需求</div>', unsafe_allow_html=True)
        requirement = st.text_area(
            "需求描述",
            value="开发一个 FastAPI 用户管理接口，支持分页查询、按角色筛选、邮箱唯一性校验，禁止 SQL 注入",
            height=130,
            placeholder="用中文描述你需要开发的功能，越详细效果越好...",
            label_visibility="collapsed",
        )

        cid1, cid2 = st.columns([5, 2])
        with cid1:
            task_id = st.text_input("任务 ID", value="", placeholder="留空自动生成", label_visibility="collapsed")
        with cid2:
            if st.button("🚀 提交任务", type="primary", disabled=st.session_state.running, use_container_width=True):
                if not requirement.strip():
                    st.error("⚠️ 请输入需求描述后再提交")
                    st.stop()
                tid = task_id.strip() or f"demo_{datetime.now().strftime('%H%M%S')}"

                with st.spinner("🔄 正在提交任务到后端..."):
                    headers = {}
                    if not st.session_state.use_mock:
                        provider = st.session_state.selected_provider
                        model = st.session_state.selected_model
                        api_key = st.session_state.api_keys.get(provider, "")
                        if not api_key.strip():
                            st.warning("⚠️ 未提供 API Key，后端将使用环境变量或默认配置")
                        else:
                            headers["X-API-Key"] = api_key
                        sc, data = api_call(
                            "POST", f"/api/agent/run/{tid}",
                            requirement=requirement, mock="off",
                            provider=provider, model_name=model,
                            headers=headers,
                        )
                    else:
                        sc, data = api_call(
                            "POST", f"/api/agent/run/{tid}",
                            requirement=requirement, mock=st.session_state.mock_route,
                        )

                if sc == 200:
                    reset_task_state()
                    st.session_state.running = True
                    st.session_state.current_task_id = tid
                    st.session_state._last_ws_ts = time.time()
                    st.session_state._ws_status = "connecting"
                    st.session_state._task_start_time = time.time()
                    if data.get("completed"):
                        st.session_state.run_result = data
                        st.session_state.live_state = data
                    else:
                        st.session_state.run_result = None
                        st.session_state.live_state = None
                    st.rerun()
                else:
                    st.error(f"提交失败: {data.get('detail', 'Unknown error')}")
                    if data.get("error_info"):
                        error_banner.render(data["error_info"])

        st.markdown('</div>', unsafe_allow_html=True)  # close .card from input section

    # ── Config section ──
    with col_config:
        st.markdown('<div class="card">', unsafe_allow_html=True)
        st.markdown('<div class="card-header">⚙️ 运行模式</div>', unsafe_allow_html=True)
        use_mock = st.toggle("Mock 演示模式", key="use_mock",
                             help="开启：预脚本响应，无需 API Key | 关闭：真实 LLM API 调用")

        if use_mock:
            mock_route = st.selectbox(
                "演示路线",
                ["golden (全部通过)", "fix (修复后通过)", "hitl (触发人工介入)"],
                index=0, key="mock_route_sel",
            )
            st.session_state.mock_route = mock_route.split(" ")[0]
            st.markdown('<div class="subtle" style="margin-top:6px;">无需 API Key，使用预脚本 LLM 响应</div>', unsafe_allow_html=True)

        # F7: Always show model selector — disabled under mock mode with tooltip
        models_data = load_model_registry()
        if models_data:
            provider_keys = list(models_data.keys())
            provider_labels = [
                f"{PROVIDER_ICONS.get(k, '🔌')} {models_data[k]['label']}"
                for k in provider_keys
            ]
            sel_label = provider_labels[provider_keys.index(st.session_state.selected_provider)] \
                if st.session_state.selected_provider in provider_keys else provider_labels[0]
            with st.expander(f"🤖 模型: {sel_label}", expanded=not use_mock):
                if use_mock:
                    st.caption("ℹ️ Mock 模式下模型仅作展示，不会实际调用 API")
                selected_provider_key = st.selectbox(
                    "厂商", provider_keys,
                    index=provider_keys.index(st.session_state.selected_provider)
                    if st.session_state.selected_provider in provider_keys else 0,
                    format_func=lambda k: f"{PROVIDER_ICONS.get(k, '🔌')} {models_data[k]['label']}",
                    label_visibility="collapsed",
                    disabled=use_mock,
                )
                if selected_provider_key != st.session_state.selected_provider:
                    st.session_state.selected_provider = selected_provider_key
                    provider_models = models_data[selected_provider_key]["models"]
                    default_model = models_data[selected_provider_key]["default_model"]
                    st.session_state.selected_model = (
                        default_model if default_model in provider_models
                        else provider_models[0] if provider_models else "unknown"
                    )
                    st.rerun()

                provider_models = models_data[st.session_state.selected_provider]["models"]
                selected_model = st.selectbox(
                    "模型", provider_models,
                    index=provider_models.index(st.session_state.selected_model)
                    if st.session_state.selected_model in provider_models else 0,
                    label_visibility="collapsed",
                    disabled=use_mock,
                )
                st.session_state.selected_model = selected_model

                provider = st.session_state.selected_provider
                current_key = st.session_state.api_keys.get(provider, "")
                show_key = st.checkbox("👁 显示 API Key", value=False, key=f"show_apikey_{provider}")
                api_key_input = st.text_input(
                    "API Key", value=current_key,
                    type="default" if show_key else "password",
                    placeholder=f"输入 {models_data[provider]['label']} API Key...",
                    key=f"apikey_{provider}", label_visibility="collapsed",
                )
                st.session_state.api_keys[provider] = api_key_input
                st.markdown(
                    f'<div class="subtle" style="margin-top:4px;">'
                    f'Base URL: {html.escape(str(models_data[provider]["base_url"]))}</div>',
                    unsafe_allow_html=True,
                )
        else:
            st.warning("无法加载模型列表，请确认后端已启动")
        st.markdown('</div>', unsafe_allow_html=True)

        # Pipeline preview
        with st.expander("🔄 流水线预览", expanded=False):
            cols_pv = st.columns(len(PIPELINE_NODES))
            for i, (node, icon, label) in enumerate(PIPELINE_NODES):
                with cols_pv[i]:
                    if node == "parallel":
                        st.markdown(
                            f'<div style="text-align:center; padding:8px 0; border:1px dashed {C_PRIMARY_LIGHT}; border-radius:8px; background:rgba(79,70,229,0.04);">'
                            f'<div style="font-size:18px;">🔍👀</div>'
                            f'<div style="font-size:10px; font-weight:500; color:{C_PRIMARY_LIGHT}; margin-top:2px;">扫描 ‖ 评审</div>'
                            f'<div style="font-size:9px; color:{C_GRAY};">并行</div></div>',
                            unsafe_allow_html=True,
                        )
                    else:
                        st.markdown(
                            f'<div style="text-align:center; padding:8px 0;">'
                            f'<div style="font-size:20px;">{icon}</div>'
                            f'<div style="font-size:11px; font-weight:500; color:{C_GRAY}; margin-top:2px;">{label}</div></div>',
                            unsafe_allow_html=True,
                        )

    # ── Runtime monitoring ──
    if st.session_state.running and st.session_state.current_task_id:
        # Warn before leaving page while task is running
        st.markdown("""
        <script>
        window._cf_task_running = true;
        window.addEventListener('beforeunload', function(e) {
            if (window._cf_task_running) {
                e.preventDefault();
                e.returnValue = '流水线正在运行中，确定要离开吗？';
            }
        });
        </script>
        """, unsafe_allow_html=True)

        tid = st.session_state.current_task_id
        st.markdown('<hr class="section-divider-heavy">', unsafe_allow_html=True)
        state = refresh_live_state(tid)
        current = state.get("current_stage", "planning")
        hitl_active = state.get("correction_active", False)
        clarify_active = state.get("clarification_active", False)

        # Status banner — use shared component
        if state.get("error"):
            error_banner.render(state.get("error_info"))
            sse_clear(tid)
            st.session_state.running = False
            st.markdown("""<script>window._cf_task_running = false;</script>""", unsafe_allow_html=True)
        elif clarify_active:
            status_banner(TaskStatus.CLARIFY, task_id=tid)
        elif hitl_active:
            status_banner(TaskStatus.HITL, task_id=tid)
        elif state.get("completed"):
            status_banner(TaskStatus.COMPLETED, task_id=tid)
            sse_clear(tid)
            st.session_state.run_result = state
            st.session_state.running = False
            st.markdown("""<script>window._cf_task_running = false;</script>""", unsafe_allow_html=True)
            version = state.get("package_version", 1)
            zip_bytes = download_package_bytes(tid, version)
            if zip_bytes is not None:
                st.download_button(
                    label=f"📥 下载交付物 v{version} (ZIP)",
                    data=zip_bytes, file_name=f"{tid}_v{version}.zip",
                    mime="application/zip", use_container_width=True,
                )
                st.caption(f"版本 v{version} · 共 {state.get('fix_count', 0)} 次修正")
            else:
                st.warning("⚠️ 无法获取交付物文件，可能已被清理或后端不可达")
        else:
            ws_status = st.session_state.get("_ws_status", "disconnected")
            ws_dot = {"connected": "🟢", "connecting": "🟡"}.get(ws_status, "🔴")
            ws_label = {"connected": "实时", "connecting": "连接中"}.get(ws_status, "轮询")
            elapsed = time.time() - st.session_state.get("_task_start_time", time.time())
            elapsed_str = f"{int(elapsed // 60)}分{int(elapsed % 60)}秒"
            st.markdown(
                f'<div class="status-banner status-running">'
                f'🔄 流水线运行中 · 当前: <b>{html.escape(str(current))}</b> · 修正: {state.get("fix_count", 0)} 次'
                f'<span style="margin-left:12px;font-size:12px;opacity:0.8;">⏱️ {elapsed_str}</span>'
                f'<span style="float:right;font-size:12px;">{ws_dot} {ws_label}</span></div>',
                unsafe_allow_html=True,
            )

        # DAG
        if state:
            dag.render(current, state.get("node_timings", {}), hitl_active)

        # Metric cards — use shared stat_card component
        if state:
            m1, m2, m3, m4 = st.columns(4)
            with m1:
                stat_card(len(state.get("agent_confidences", {})), "Agent 参与数")
            with m2:
                stat_card(len(state.get("node_timings", {})), "已完成阶段")
            with m3:
                stat_card(state.get("fix_count", 0), "修正次数")
            with m4:
                total_tokens = sum(state.get("token_usage", {}).values()) or 0
                stat_card(total_tokens, "Token 消耗")

        # Auto-refresh — WS-priority with async-safe polling fallback
        if st.session_state.running and not hitl_active and not clarify_active and not state.get("completed"):

            def _on_sse(latest):
                """Merge SSE event delta into live_state."""
                cur = st.session_state.get("live_state") or {}
                if latest.get("current_stage"):
                    cur["current_stage"] = latest["current_stage"]
                if latest.get("node_timings"):
                    cur.setdefault("node_timings", {}).update(latest["node_timings"])
                if latest.get("test_results") is not None:
                    cur["test_results"] = latest["test_results"]
                if latest.get("correction_active") is not None:
                    cur["correction_active"] = latest["correction_active"]
                if latest.get("completed") is not None:
                    cur["completed"] = latest["completed"]
                st.session_state.live_state = cur

            auto_refresh(
                tid,
                lambda: refresh_live_state(tid, force=True),
                state=state,
                on_sse_event=_on_sse,
            )

        # ── Clarification section ──
        if clarify_active:
            _render_clarify_panel(tid, state)

        # ── HITL correction section ──
        if hitl_active:
            _render_hitl_panel(tid, state)

        # Action buttons
        cbtn1, cbtn2, _ = st.columns([1, 1, 4])
        with cbtn1:
            if st.button("🔄 刷新状态", use_container_width=True):
                st.rerun()
        with cbtn2:
            if st.button("📦 查看交付物 →", use_container_width=True):
                st.session_state.running = False
                st.session_state.nav_page = "delivery"
                st.rerun()

    # ── Completed summary ──
    if not st.session_state.running and st.session_state.run_result:
        _render_completed_summary(st.session_state.run_result)
