from __future__ import annotations

import asyncio
import logging
import os
import sys
from datetime import datetime, timedelta, timezone

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_agent_registry, get_db, get_observation_logger, get_tool_whitelist
from app.harness.agent_lifecycle import AgentDefinition
from app.harness.interceptor import ExceptionInterceptor, Severity
from app.harness.sandbox import ToolDefinition
from app.models.harness_batch import HarnessTestBatch
from app.models.harness_case import HarnessTestCase
from app.models.harness_report import HarnessReport

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/harness")

# Track in-flight background batch runs so they can be cancelled during shutdown
_bg_batches: dict[str, asyncio.Task] = {}
_bg_batches_lock = asyncio.Lock()


async def cancel_background_batches():
    """Cancel all in-flight background batch tasks — call during graceful shutdown."""
    async with _bg_batches_lock:
        for batch_id, task in list(_bg_batches.items()):
            task.cancel()
        _bg_batches.clear()


# ── Request models ──

class CreateTestCaseRequest(BaseModel):
    case_name: str = "untitled"
    raw_requirement: str = ""
    model_switch: str | None = None
    enable_context_compress: bool = True
    enable_rag: bool = True
    eval_threshold: float | None = None


class ImportTestCaseItem(BaseModel):
    case_name: str = "untitled"
    raw_requirement: str = ""
    model_switch: str | None = None
    enable_context_compress: bool = True
    enable_rag: bool = True
    eval_threshold: float | None = None


class ImportTestCasesRequest(BaseModel):
    cases: list[ImportTestCaseItem] = []


class RunBatchRequest(BaseModel):
    case_ids: list[str] = []
    concurrency: int = Field(default=10, ge=1, le=100)
    mock_mode: str = "golden"
    tdd_mode: bool = False
    timeout_per_case: int = Field(default=300, ge=10, le=3600)


class AgentRegisterRequest(BaseModel):
    role: str = Field(...)
    description: str = Field(default="")
    model_provider: str | None = None
    temperature: float = 0.2
    max_tokens: int = 4096
    context_permissions: dict[str, str] = Field(default_factory=dict)
    tool_whitelist: list[str] = Field(default_factory=list)


class ToolRegisterRequest(BaseModel):
    name: str = Field(...)
    tool_type: str = Field(...)
    description: str = ""
    timeout: int = 60
    memory_limit_mb: int = 512


class PermissionUpdateRequest(BaseModel):
    agent_role: str = Field(...)
    tool_whitelist: list[str] = Field(default_factory=list)


@router.post("/agent/register")
async def register_agent(
    config: AgentRegisterRequest,
    db: AsyncSession = Depends(get_db),
    registry=Depends(get_agent_registry),
):
    definition = AgentDefinition(
        role=config.role,
        description=config.description,
        model_provider=config.model_provider,
        temperature=config.temperature,
        max_tokens=config.max_tokens,
        context_permissions=config.context_permissions,
        tool_whitelist=config.tool_whitelist,
    )
    try:
        registry.register(definition)
    except Exception as e:
        return {"code": 5003, "msg": str(e), "data": None}
    return {"code": 0, "msg": "success", "data": {"role": definition.role}}


@router.get("/agent/list")
async def list_agents(
    db: AsyncSession = Depends(get_db),
    registry=Depends(get_agent_registry),
):
    agents = registry.list_definitions()
    return {"code": 0, "msg": "success", "data": {"agents": agents}}


@router.get("/agent/status/{agent_role}")
async def agent_status(
    agent_role: str,
    db: AsyncSession = Depends(get_db),
    registry=Depends(get_agent_registry),
):
    status = registry.get_status(agent_role)
    return {"code": 0, "msg": "success", "data": status}


@router.post("/test/case/create")
async def create_test_case(
    config: CreateTestCaseRequest,
    db: AsyncSession = Depends(get_db),
):
    """Create a single test case for batch regression testing."""
    case = HarnessTestCase(
        case_name=config.case_name,
        raw_requirement=config.raw_requirement,
        model_switch=config.model_switch,
        enable_context_compress=config.enable_context_compress,
        enable_rag=config.enable_rag,
        eval_threshold=config.eval_threshold,
    )
    db.add(case)
    await db.flush()
    await db.refresh(case)
    return {
        "code": 0, "msg": "success",
        "data": {
            "case_id": case.case_id,
            "case_name": case.case_name,
            "created_at": case.created_at.isoformat() if case.created_at else None,
        },
    }


@router.post("/test/case/import")
async def import_test_cases(
    config: ImportTestCasesRequest,
    db: AsyncSession = Depends(get_db),
):
    """Bulk-import test cases from a list."""
    cases_data = config.cases
    if not cases_data:
        return {"code": 5003, "msg": "cases list is empty", "data": None}
    if len(cases_data) > 500:
        return {"code": 5003, "msg": f"Too many cases: {len(cases_data)} (max 500)", "data": None}

    created = []
    for item in cases_data:
        case = HarnessTestCase(
            case_name=item.case_name,
            raw_requirement=item.raw_requirement,
            model_switch=item.model_switch,
            enable_context_compress=item.enable_context_compress,
            enable_rag=item.enable_rag,
            eval_threshold=item.eval_threshold,
        )
        db.add(case)
        created.append(case)

    await db.flush()
    case_ids = [c.case_id for c in created]
    return {
        "code": 0, "msg": "success",
        "data": {"created_count": len(case_ids), "case_ids": case_ids},
    }


@router.get("/test/case/list")
async def list_test_cases(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    search: str = Query("", description="Fuzzy search by case_name"),
    db: AsyncSession = Depends(get_db),
):
    """List test cases with pagination and optional fuzzy search."""
    base = select(HarnessTestCase)
    if search.strip():
        base = base.where(HarnessTestCase.case_name.ilike(f"%{search.strip()}%"))

    count_q = select(func.count()).select_from(base.subquery())
    total = (await db.execute(count_q)).scalar() or 0

    rows = (await db.execute(
        base.order_by(HarnessTestCase.created_at.desc())
        .offset((page - 1) * size)
        .limit(size)
    )).scalars().all()

    items = [
        {
            "case_id": r.case_id,
            "case_name": r.case_name,
            "raw_requirement": (r.raw_requirement or "")[:200],
            "model_switch": r.model_switch,
            "enable_context_compress": r.enable_context_compress,
            "enable_rag": r.enable_rag,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
    return {"code": 0, "msg": "success", "data": {"total": total, "page": page, "size": size, "items": items}}


@router.delete("/test/case/{case_id}")
async def delete_test_case(
    case_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Delete a test case by ID."""
    case = await db.scalar(select(HarnessTestCase).where(HarnessTestCase.case_id == case_id))
    if case is None:
        return {"code": 5001, "msg": f"Test case not found: {case_id}", "data": None}
    await db.delete(case)
    await db.flush()
    return {"code": 0, "msg": "success", "data": {"case_id": case_id, "deleted": True}}


@router.post("/test/batch/run")
async def run_batch(
    config: RunBatchRequest,
    db: AsyncSession = Depends(get_db),
):
    """Run a batch of test cases through the pipeline concurrently.

    Request body::

        {
            "case_ids": ["id1", "id2", ...],
            "concurrency": 10,
            "mock_mode": "golden",
            "tdd_mode": false,
            "timeout_per_case": 300
        }

    Returns a *batch_id* — poll ``GET /test/batch/status/{batch_id}`` for progress
    and ``GET /test/report/{batch_id}`` for the final report.
    """
    from app.core.deps import create_orchestrator
    from app.harness.executor import BatchConfig, BatchExecutor
    from app.models.harness_batch import HarnessTestBatch
    case_ids = config.case_ids
    if not case_ids:
        return {"code": 5003, "msg": "case_ids is required", "data": None}
    if len(case_ids) > 200:
        return {"code": 5003, "msg": f"Too many cases: {len(case_ids)} (max 200)", "data": None}

    # Fetch cases from DB
    cases: list[HarnessTestCase] = []
    for cid in case_ids:
        case = await db.scalar(select(HarnessTestCase).where(HarnessTestCase.case_id == cid))
        if case is None:
            return {"code": 5001, "msg": f"Test case not found: {cid}", "data": None}
        cases.append(case)

    # Create batch record
    batch = HarnessTestBatch(
        case_ids={"ids": case_ids},
        status="pending",
    )
    db.add(batch)
    await db.flush()
    await db.refresh(batch)

    # Build executor and launch
    batch_config = BatchConfig(
        concurrency=min(config.concurrency, 50),
        mock_mode=config.mock_mode,
        tdd_mode=config.tdd_mode,
        timeout_per_case=config.timeout_per_case,
    )

    try:
        from app.core.deps import get_db_sessionmaker
        executor = BatchExecutor(
            orchestrator_factory=create_orchestrator,
            db_session_factory=get_db_sessionmaker,
        )
    except Exception:
        logger.warning(
            "BatchExecutor: DB session factory unavailable — running without DB persistence",
            exc_info=True,
        )
        executor = BatchExecutor(orchestrator_factory=create_orchestrator)

    # Fire and forget — the batch runs in background
    async def _run_batch_safe():
        try:
            await executor.run_batch(batch.batch_id, cases, batch_config)
        except Exception:
            logger.exception(f"Batch {batch.batch_id} failed")
        finally:
            async with _bg_batches_lock:
                _bg_batches.pop(batch.batch_id, None)

    task = asyncio.create_task(_run_batch_safe())
    async with _bg_batches_lock:
        _bg_batches[batch.batch_id] = task

    return {
        "code": 0, "msg": "success",
        "data": {
            "batch_id": batch.batch_id,
            "total_cases": len(cases),
            "status": "running",
            "concurrency": batch_config.concurrency,
            "mock_mode": batch_config.mock_mode,
        },
    }


@router.get("/test/batch/status/{batch_id}")
async def batch_status(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Get live status of a running batch."""
    batch = await db.scalar(select(HarnessTestBatch).where(HarnessTestBatch.batch_id == batch_id))
    if batch is None:
        return {"code": 5004, "msg": f"Batch not found: {batch_id}", "data": None}

    return {
        "code": 0, "msg": "success",
        "data": {
            "batch_id": batch.batch_id,
            "status": batch.status,
            "started_at": batch.started_at.isoformat() if batch.started_at else None,
            "completed_at": batch.completed_at.isoformat() if batch.completed_at else None,
            "case_ids": batch.case_ids,
        },
    }


@router.get("/test/report/{batch_id}")
async def get_report(
    batch_id: str,
    format: str = Query("json", description="Output format: json | markdown"),
    db: AsyncSession = Depends(get_db),
):
    """Get the aggregated report for a completed batch."""
    from app.models.harness_batch import HarnessTestBatch
    batch = await db.scalar(select(HarnessTestBatch).where(HarnessTestBatch.batch_id == batch_id))
    if batch is None:
        return {"code": 5004, "msg": f"Batch not found: {batch_id}", "data": None}

    report = await db.scalar(
        select(HarnessReport).where(HarnessReport.batch_id == batch_id)
    )
    if report is None:
        return {
            "code": 0, "msg": "Report not yet available",
            "data": {"batch_id": batch_id, "status": batch.status, "report": None},
        }

    if format == "markdown":
        md = _fmt_batch_report_md(batch, report)
        return {"code": 0, "msg": "success", "data": {"batch_id": batch_id, "markdown": md}}

    return {
        "code": 0, "msg": "success",
        "data": {
            "batch_id": batch_id,
            "status": batch.status,
            "pass_rate": report.pass_rate,
            "avg_token_cost": report.avg_token_cost,
            "avg_hallucination_score": report.avg_hallucination_score,
            "avg_runnable_score": report.avg_runnable_score,
            "case_results": report.case_results,
            "report_markdown": report.report_markdown,
        },
    }


def _fmt_batch_report_md(batch, report) -> str:
    """Format a batch report as Markdown."""
    lines = [
        "# 批量测试报告",
        "",
        f"**Batch ID**: {batch.batch_id}",
        f"**状态**: {batch.status}",
        f"**通过率**: {report.pass_rate:.1%}" if report.pass_rate is not None else "**通过率**: N/A",
        f"**平均 Token 成本**: {report.avg_token_cost or 0}",
        f"**开始时间**: {batch.started_at}",
        f"**完成时间**: {batch.completed_at}",
        "",
        "## 用例结果",
        "",
    ]
    case_results = report.case_results or {}
    items = case_results.get("items", [])
    if items:
        lines.append("| 用例 | 状态 | 质量分 | 耗时 | 错误 |")
        lines.append("|------|------|--------|------|------|")
        for item in items:
            status_icon = {"completed": "✅", "failed": "❌", "timeout": "⏱️"}.get(item.get("status", ""), "❓")
            error = (item.get("error") or "")[:60]
            lines.append(
                f"| {item.get('case_name', item.get('case_id', '?'))} "
                f"| {status_icon} {item.get('status', '?')} "
                f"| {item.get('quality_score', 0)} "
                f"| {item.get('duration_ms', 0):.0f}ms "
                f"| {error} |"
            )
    else:
        lines.append("暂无用例结果。")

    return "\n".join(lines)


# ── Phase 3: Trend analysis endpoints ──


@router.get("/trends/quality")
async def quality_trends(
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    """Get pass_rate trend over the last N days."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    try:
        rows = (await db.execute(
            select(
                func.date(HarnessReport.created_at).label("day"),
                func.avg(HarnessReport.pass_rate).label("avg_pass_rate"),
                func.count().label("run_count"),
            )
            .where(HarnessReport.created_at >= cutoff)
            .where(HarnessReport.pass_rate.isnot(None))
            .group_by(func.date(HarnessReport.created_at))
            .order_by(func.date(HarnessReport.created_at))
        )).all()
    except Exception as exc:
        return {"code": 5005, "msg": f"DB query failed: {exc}", "data": None}

    return {
        "code": 0, "msg": "success",
        "data": {
            "days": days,
            "points": [
                {"date": str(row.day), "avg_pass_rate": round(float(row.avg_pass_rate), 4), "runs": row.run_count}
                for row in rows
            ],
        },
    }


@router.get("/trends/agent/{agent_role}")
async def agent_trends(
    agent_role: str,
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    """Get confidence trend for a specific agent role."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    try:
        rows = (await db.execute(
            select(
                func.date(HarnessReport.created_at).label("day"),
                func.avg(HarnessReport.agent_confidences[agent_role].as_float()).label("avg_confidence"),
                func.count().label("run_count"),
            )
            .where(HarnessReport.created_at >= cutoff)
            .where(HarnessReport.agent_confidences.isnot(None))
            .group_by(func.date(HarnessReport.created_at))
            .order_by(func.date(HarnessReport.created_at))
        )).all()
    except Exception as exc:
        return {"code": 5005, "msg": f"DB query failed: {exc}", "data": None}

    return {
        "code": 0, "msg": "success",
        "data": {
            "agent_role": agent_role,
            "days": days,
            "points": [
                {"date": str(row.day), "avg_confidence": round(float(row.avg_confidence), 4) if row.avg_confidence else None, "runs": row.run_count}
                for row in rows
            ],
        },
    }


@router.get("/trends/model/{provider}")
async def model_trends(
    provider: str,
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
):
    """Get pass_rate trend for a specific LLM provider."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    try:
        rows = (await db.execute(
            select(
                func.date(HarnessReport.created_at).label("day"),
                func.avg(HarnessReport.pass_rate).label("avg_pass_rate"),
                func.count().label("run_count"),
            )
            .where(HarnessReport.created_at >= cutoff)
            .where(HarnessReport.model_provider == provider)
            .where(HarnessReport.pass_rate.isnot(None))
            .group_by(func.date(HarnessReport.created_at))
            .order_by(func.date(HarnessReport.created_at))
        )).all()
    except Exception as exc:
        return {"code": 5005, "msg": f"DB query failed: {exc}", "data": None}

    return {
        "code": 0, "msg": "success",
        "data": {
            "provider": provider,
            "days": days,
            "points": [
                {"date": str(row.day), "avg_pass_rate": round(float(row.avg_pass_rate), 4), "runs": row.run_count}
                for row in rows
            ],
        },
    }


# ── Phase 7: Health endpoint ──


@router.get("/health")
async def harness_health(
    registry=Depends(get_agent_registry),
    tools=Depends(get_tool_whitelist),
):
    """Return harness subsystem health status."""
    # Sandbox availability: pytest must be importable
    sandbox_available = False
    sandbox_mode = "subprocess"
    try:
        import pytest  # noqa: F401
        sandbox_available = True
    except ImportError:
        pass

    # Agent trust scores from registry
    agent_trust_scores: dict = {}
    fused_agents: list = []
    all_defs = registry.list_definitions()
    for d in all_defs:
        role = d.get("role", "")
        try:
            status = registry.get_status(role)
        except Exception:
            logger.warning(f"Agent status lookup failed for role={role}", exc_info=True)
            agent_trust_scores[role] = {"trust": None, "fused": False, "executions": 0, "error": "status lookup failed"}
            continue
        is_fused = status.get("status") == "fused"
        if is_fused:
            fused_agents.append(role)
        agent_trust_scores[role] = {
            "trust": status.get("trust_score"),
            "fused": is_fused,
            "executions": status.get("total_calls", 0),
        }

    # Rate limiter stats — estimate from configured limits
    rate_limiter_stats: dict = {}
    try:
        from app.core.config import get_settings
        s = get_settings()
        rate_limiter_stats = {
            "max_per_window": s.harness.max_tool_calls_per_agent,
            "window_seconds": s.harness.rate_limit_window_seconds,
        }
    except Exception:
        logger.warning("Rate limiter config fetch failed", exc_info=True)

    # Tool whitelist summary
    tool_count = len(tools.list_tools())

    return {
        "code": 0, "msg": "success",
        "data": {
            "sandbox_mode": sandbox_mode,
            "sandbox_available": sandbox_available,
            "platform": sys.platform,
            "agent_trust_scores": agent_trust_scores,
            "fused_agents": fused_agents,
            "rate_limiter_config": rate_limiter_stats,
            "registered_tools": tool_count,
        },
    }


@router.put("/agent/permission")
async def update_permission(
    req: PermissionUpdateRequest,
    db: AsyncSession = Depends(get_db),
    tools=Depends(get_tool_whitelist),
):
    try:
        tools.set_agent_tools(req.agent_role, req.tool_whitelist)
    except Exception as e:
        return {"code": 5003, "msg": str(e), "data": None}
    return {"code": 0, "msg": "success", "data": {"agent_role": req.agent_role, "updated": True}}
