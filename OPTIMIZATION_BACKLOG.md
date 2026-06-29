# CodeAgentFlow 优化待办清单

**基准版本**：V0.2.1  
**日期**：2026-06-29  
**当前状态**：272 测试全通过（254 unit + 18 integration），graph.py astream 事件驱动，frontend WS 混合模式

---

## 已完成

| # | 方向 | 类型 | 说明 |
|---|------|------|------|
| P0-1 | 测试沙箱执行 | Bug Fix | `_run_pytest_sandbox()` — subprocess 实际运行 pytest，捕获 passed/failed/errors + traceback |
| P0-2 | 测试→下游反馈闭环 | Bug Fix | `test_results` 注入 code_review + arbitration prompt，形成反馈闭环 |
| P1-3 | static_scan ‖ code_review 并行 | 性能 | 并行 fan-out/fan-in，wall-time 减少 ~25% |
| P1-5 | LLM 错误自愈重试 | 鲁棒性 | `_execute_agent_with_retry()` — 429/503/timeout 指数退避 3 次 |
| — | Correction + DocPackage 合并 | 架构 | 统一人工修正节点 + LLM 文档生成+ZIP 打包合并，7 节点流水线 |
| #1 | WebSocket 实时推送 | 体验 | `graph.astream` 事件驱动 + EventBus pub/sub + `/ws/{task_id}` endpoint + 前端 JS 注入混合模式（WS 实时 + 0.5s 轮询降级）|
| #4 | 增量修正路由 | 性能 | FixScope 扩展为 FULL/TEST_ONLY/DOC_ONLY/CONFIG，DOC_ONLY/CONFIG 直达 doc_package（跳过全链路）|

---

## P1 — 高价值改进

### #2 — RAG 端到端集成

**现状**：`app/rag/` chunker/indexer/retriever 全部通过单元测试（chunker 10 + indexer 5），但未接入编排流水线。

**方案**：
- planning 节点：RAG 检索相似历史需求 → 参考其拆解结构
- code_dev 节点：RAG 检索相似代码片段 → 注入为 few-shot 上下文
- 检索触发条件：需求关键词 + 任务类型 + 技术栈匹配
- 溯源标记：生成代码注释携带 RAG 分片 ID（FP-014 已设计但未连线）

**影响**：代码生成质量提升，减少 LLM 幻觉，积累项目知识库

**涉及文件**：`app/rag/`、`app/orchestration/graph.py`、`app/agents/base.py`（prompt 注入点）

---

### #3 — 代码自检（打包前冒烟测试）

**现状**：doc_package 有 5 维度质量门（文档完整性/API覆盖度/依赖精度/产出物完整度/安全态势），但不对最终产物做实际运行验证。

**方案**：
- doc_package 前增加 `smoke_check` 子步骤：
  1. 临时目录安装依赖（`pip install -r requirements.txt`）
  2. `python -c "import <module>"` 验证代码可导入
  3. `pytest --collect-only` 验证测试可发现
- 冒烟失败 → 质量门降级为警告，交付物标记 `smoke: failed`
- 可选升级为硬阻断（生产模式必过）

**影响**：拦截“代码生成通过但依赖缺失/import 报错/跑不起来”的情况

**涉及文件**：`app/orchestration/graph.py`（`_node_doc_package`）、`app/orchestration/state.py`

---

### #5 — graph.py 模块拆分

**现状**：1748 行单体文件，包含 7 节点 + 4 路由 + sandbox + retry + correction 解析 + resume + 3 工具方法。

**方案**：
```
app/orchestration/
├── nodes/
│   ├── __init__.py
│   ├── planning.py
│   ├── code_dev.py
│   ├── unit_test.py
│   ├── static_scan.py
│   ├── code_review.py
│   ├── arbitration.py
│   ├── correction.py
│   └── doc_package.py
├── routing.py          # _route_correction, _route_arbitration_fallback
├── sandbox.py           # _run_pytest_sandbox, _fmt_test_results, smoke_check
├── retry.py             # _execute_agent_with_retry
├── correction_utils.py  # _parse_correction_instruction, CorrectionInstruction
├── graph.py             # 仅保留 build_graph + AgentOrchestrator 主类
├── state.py
└── resume.py            # resume 逻辑
```

**影响**：可维护性、可测试性（每个节点可独立 mock 测试）

**涉及文件**：`app/orchestration/` 目录所有文件

---

## P2 — 中期改进

### #6 — Agent Prompt 版本化与 A/B 测试

**现状**：7 个 System Prompt 硬编码为 `base.py` 中的字符串常量，无版本追踪。

**方案**：
- Prompt 外置为 YAML/Markdown 文件：`config/prompts/v1/planning.yaml`
- 元数据：版本号、作者、修改日期、性能评分
- A/B 测试框架：同输入跑两个 prompt 版本，对比输出质量（仲裁评分/人工评分）
- Prompt 热加载（无需重启服务）

**影响**：系统化 prompt engineering，可量化对比优化效果

**涉及文件**：`app/agents/base.py`（改为从文件加载）、`config/prompts/`（新增目录）

---

### #7 — 真实 LLM 端到端验收

**现状**：全部 272 测试使用 MockLLMProvider，验证了协议正确性但未验证真实 LLM 输出质量。

**方案**：
- 选择 2-3 个核心场景（golden path / fix_once / correction），用真实 LLM 跑端到端
- 记录真实耗时基线（对比 Mock 3-8s → 真实 40-120s）
- 输出质量人工评分（代码正确性/测试覆盖率/文档可用性）
- 重复运行 3 次检测稳定性（LLM 输出的随机性 → 仲裁算法的鲁棒性）

**影响**：填补目前最大测试盲区，验证系统在真实环境下的可用性

**涉及文件**：新增大文件 `tests/e2e/` 目录

---

### #8 — 多任务并行调度

**现状**：不同 task_id 可并发提交（`asyncio.create_task`），但没有并发上限控制、优先级队列、资源配额。

**方案**：
- `asyncio.Semaphore(N)` 限制最大并发流水线数（默认 N=3）
- 优先级队列：`asyncio.PriorityQueue`，紧急任务插队
- per-user 并发限制：单用户最多 1 个运行中任务
- 沙箱容器池预热：预启动 N 个容器减少冷启动时间
- API 返回队列位置：`GET /api/agent/state/{id}` 增加 `queue_position` 字段

**影响**：支持 10+ 用户同时使用，资源可控

**涉及文件**：`app/api/agent.py`、`app/orchestration/graph.py`

---

### #9 — OpenAPI 自动提取

**现状**：FastAPI `/docs` 自动生成 OpenAPI schema，但 doc_package 不利用它——文档由 LLM 凭空编造，可能和实际端点不一致。

**方案**：
- doc_package 从 FastAPI `app.openapi()` 提取完整 schema
- AST 解析路由处理函数，提取 docstring、参数类型、返回值
- 生成精确的 API 参考文档（端点/方法/参数/响应/错误码）
- 与 LLM 生成的高级文档合并（LLM 负责架构/使用场景/快速开始，OpenAPI 负责精确接口）

**影响**：消灭“文档说有两个参数，代码只接受一个”类 bug

**涉及文件**：`app/orchestration/graph.py`（`_node_doc_package`）

---

### #10 — CI/CD 流水线

**现状**：无自动化 CI，依赖开发人员手动 `pytest`。

**方案** GitHub Actions：
- PR 触发：`ruff check` → `pytest unit` → `pytest integration` → `pip-audit` 安全扫描
- main 合并触发：全部测试 + 构建 Docker 镜像 + 推送到 registry
- PostgreSQL service container：解决 5 个 DB 依赖测试无法在 CI 运行的问题
- 测试报告：pytest-html 输出，上传为 artifact

**影响**：合并前自动拦截回归，无需人工跑测试

**涉及文件**：`.github/workflows/ci.yml`（新增）、`.github/workflows/cd.yml`（新增）

---

### #11 — 流式输出（SSE）

**现状**：LLM 调用是同步的，前端只能在节点完成后看到结果。

**方案**：
- 各 Agent 改为 streaming 调用（`stream=True`）
- FastAPI SSE endpoint 推送生成过程 chunk
- 前端展示：实时打字机效果 + 当前节点进度条
- 降级：非 streaming 模式仍可用

**影响**：消除“黑盒感”，用户看到每个 Agent 实时思考过程

**涉及文件**：`app/llm/`、`app/agents/base.py`、`app/api/agent.py`、`frontend/app.py`

---

## 优先级排序

| 优先级 | 编号 | 方向 | 理由 |
|--------|------|------|------|
| **短期** | #2 | RAG 集成 | 提升生成质量 |
| **短期** | #3 | 代码自检 | 拦截"跑不起来"的交付物 |
| **短期** | #5 | graph.py 拆分 | 降低维护成本，为后续铺路 |
| **中期** | #10 | CI/CD | 自动化测试+安全扫描 |
| **中期** | #9 | OpenAPI 提取 | 文档精确度 |
| **中期** | #7 | 真实 LLM 验收 | 填补测试盲区 |
| **长期** | #6 | Prompt A/B | 系统化 prompt 优化 |
| **长期** | #8 | 多任务调度 | 多用户生产环境 |
| **长期** | #11 | SSE 流式输出 | 交互体验 |

---

## 优化对整体架构的影响

```
当前流水线：
planning → code_dev → unit_test → scan‖review → arbitration → correction → doc_package

✅ #1 WebSocket 注入点（astream 每节点推送事件 → EventBus → /ws/{task_id}）
#2 RAG 注入点（planning + code_dev 的 context 注入）
#3 自检注入点（doc_package 前）
✅ #4 路由优化（correction: DOC_ONLY/CONFIG → doc_package 快速通道）
#11 SSE 注入点（每个 LLM 调用改为 streaming）
```
