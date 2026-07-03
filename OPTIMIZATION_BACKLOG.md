# CodeAgentFlow 优化待办清单

**基准版本**：V0.2.2  
**日期**：2026-07-02  
**当前状态**：325+ 测试（Agent/编排相关 111/111、Agent API 集成 8/8 已复验；3 个通用 API 测试需 PostgreSQL）

---

## 已完成

| # | 方向 | 类型 | 说明 |
|---|------|------|------|
| P0-1 | 测试沙箱执行 | Bug Fix | `_run_pytest_sandbox()` — subprocess 实际运行 pytest，捕获 passed/failed/errors + traceback |
| P0-2 | 测试→下游反馈闭环 | Bug Fix | `test_results` 注入 code_review + arbitration prompt，形成反馈闭环 |
| P1-3 | static_scan ‖ code_review 并行 | 性能 | 并行 fan-out/fan-in，wall-time 减少 ~25% |
| P1-5 | LLM/Agent 输出自愈重试 | 鲁棒性 | `_execute_agent_with_retry()` — 429/503/timeout 指数退避；Agent 自检失败时反馈式重试 |
| — | Correction + DocPackage 合并 | 架构 | 统一人工修正节点 + LLM 文档生成+ZIP 打包合并，7 节点流水线 |
| #1 | WebSocket 实时推送 | 体验 | `graph.astream` 事件驱动 + EventBus pub/sub + `/ws/{task_id}` endpoint + 前端 JS 注入混合模式（WS 实时 + 0.5s 轮询降级）|
| #4 | 增量修正路由 | 性能 | FixScope 扩展为 FULL/TEST_ONLY/DOC_ONLY/CONFIG；FixType 精准路由到 code_dev/unit_test/static_scan/code_review；DOC_ONLY/CONFIG 直达 doc_package |
| #4a | 修正 Agent 证据注入 | 质量 | `app/correction/context.py` 结构化失败证据、修改边界、验证要求；连续无效修正升级 HITL |
| #3 | 代码自检（打包前冒烟测试） | 质量 | doc_package 前执行 import 检查、pytest collect、依赖清单检查；结果写入质量报告和 ZIP |
| #12 | 三层记忆系统 | 架构 | L2 情节记忆（PipelineEpisode 持久化，流水线冷启动恢复）+ L3 语义记忆（跨任务知识复用，自动从交付物提取）+ MemoryMetrics 可观测性，DB 不可用时自动降级 |
| #6a | Agent Prompt/契约/自检基础版 | 质量 | Prompt v1 外置；Pydantic 输出契约；按角色自检与反馈式重试；能力边界写入 prompt |

---

## P1 — 高价值改进

### #2 — RAG 端到端集成 ✅ (2026-06-30)

**现状**：`app/rag/` chunker/indexer/retriever 全部通过单元测试（chunker 17 + indexer 9 + reranker 4），已接入编排流水线。

**已实施**：
- planning 节点：RAG 检索相似历史需求 → 参考其拆解结构
- code_dev 节点：RAG 检索相似代码片段 → 注入为 few-shot 上下文
- doc_package 节点：自动将产物 chunk + embed + index 写入知识库
- Embedding：默认阿里云 DashScope text-embedding-v3（1024维），支持 OpenAI / 本地 BGE-M3 切换
- Reranker：RRF 零成本融合 + Cross-encoder / LLM 可选
- Chunker：Python 采用 AST 边界检测（正则 fallback）
- 数据库：pgvector HNSW 索引 (vector_cosine_ops, m=16, ef_construction=64)
- 配置：`RAG_EMBEDDING_PROVIDER`, `RAG_EMBEDDING_MODEL`, `RAG_EMBEDDING_DIM`, `RAG_RERANKER`

**涉及文件**：`app/rag/`、`app/orchestration/graph.py`、`app/core/config.py`、`app/models/rag_chunk.py`、`migrations/versions/`、`tests/unit/rag/`

---

### #3 — 代码自检（打包前冒烟测试） ✅ (2026-07-02)

**现状**：已接入 `doc_package`，在 ZIP 打包前执行交付自检，并把结果写入 `delivery_self_check`、质量报告和 `reports/delivery_self_check.md`。

**已实施**：
- 临时目录写出生成代码和测试文件，隔离运行自检
- import 检查：逐个导入生成模块，发现缺失依赖/顶层导入错误
- pytest collect：执行 `python -m pytest --collect-only -q`，确保测试可发现
- 依赖检查：从 AST 提取第三方依赖并生成 requirements，未知包名标记为警告
- 本地包导入排除：`app.*` 等生成代码内部包不再进入 requirements
- 质量门新增“交付自检”维度，失败会降低综合评分
- EpisodeStore 持久化恢复 `delivery_self_check`

**影响**：拦截“代码生成通过但依赖缺失/import 报错/跑不起来”的情况

**涉及文件**：`app/orchestration/graph.py`（`_node_doc_package`）、`app/orchestration/state.py`、`app/memory/episode_store.py`、`tests/unit/orchestration/test_graph.py`

---

### #5 — graph.py 模块拆分

**现状**：第一阶段已完成，交付打包辅助、AST 提取、运行清单生成、质量门和交付前自检已迁出到 `app/delivery/`。`graph.py` 仍保留 7 节点 + FixScope/FixType 修正路由 + sandbox + retry + correction 解析 + resume + RAG/记忆辅助方法，后续继续拆分节点和运行时辅助。

**后续方案**：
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

**已完成**：
- `app/delivery/formatters.py`：交付 Markdown/README 格式化
- `app/delivery/inspectors.py`：import、FastAPI route、Pydantic model AST 提取
- `app/delivery/manifests.py`：requirements、Makefile、Dockerfile、CHANGELOG 生成
- `app/delivery/self_check.py`：import 检查、pytest collect、依赖检查
- `app/delivery/quality.py`：交付质量门评分

**涉及文件**：`app/orchestration/`、`app/delivery/`、`tests/unit/orchestration/test_graph.py`

---

## P2 — 中期改进

### #6 — Agent Prompt 版本化与 A/B 测试

**现状**：基础版本已完成。7 个 Agent 已支持从 `config/prompts/*_agent.v1.yaml` 加载外置 prompt，Agent 实例记录 `prompt_version/prompt_source`，并支持通过 `CODEAGENTFLOW_PROMPT_VERSION` 切换版本。输出侧已新增 `app/agents/contracts.py` 和 `app/agents/self_check.py`，对各 Agent JSON 输出做 Pydantic 契约校验、默认值补齐、角色边界自检和反馈式重试。v1 prompt 已强化职责边界并加入公开工作流检查点：Planning 的 `sub_tasks` 只放实现任务，测试/文档目标进入 `test_plan/doc_plan`；UnitTest/DocGen 只消费对应计划；Arbitration 输出目标节点、目标文件、证据、验证方式和可选 `fix_plan`。修正上下文已按 pytest 失败、契约错误、高危扫描、评审 must_fix、仲裁建议、交付自检的顺序注入证据。

**后续方案**：
- 为 prompt 文件补充作者、修改日期、适用场景、历史质量评分等元数据
- A/B 测试框架：同输入跑两个 prompt 版本，对比输出质量（仲裁评分/人工评分）
- Prompt 热加载（无需重启服务）
- 将 `contract_errors` 纳入仲裁冲突和 Agent 评分
- 让 `test_plan/doc_plan/fix_plan` 在前端详情面板中可视化

**影响**：系统化 prompt engineering，可量化对比优化效果

**涉及文件**：`app/agents/base.py`、`app/agents/prompts.py`、`app/agents/contracts.py`、`app/agents/self_check.py`、`config/prompts/`、`config/agents.yaml`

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
| ✅ 已完成 | #2 | RAG 集成 | 提升生成质量，闭环知识库 |
| ✅ 已完成 | #12 | 三层记忆系统 | L2+L3 持久化记忆，冷启动恢复 |
| ✅ 已完成 | #4 | 人工修正精准路由 | 前端 fix_type 透传，后端按 FixType/FixScope 恢复到最相关节点 |
| ✅ 已完成 | #3 | 代码自检 | 拦截"跑不起来"的交付物 |
| ✅ 已完成 | #6a | Agent 自检/边界基础版 | Prompt v1 + 输出契约 + 分角色自检 + 反馈式重试 |
| ✅ 已完成 | #6b | Agent 公开工作流 | 7 个 prompt 检查点 + test_plan/doc_plan/fix_plan + 修正证据优先级 |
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
✅ #2 RAG 注入点（planning + code_dev 的 context 注入 + doc_package 自动入库）
✅ #3 自检注入点（doc_package 前：import + pytest collect + 依赖检查）
✅ #4 路由优化（correction: DOC_ONLY/CONFIG → doc_package 快速通道；security/performance → static_scan；logic → code_dev；style → code_review；coverage/general/test_only → unit_test）
✅ #12 记忆系统（L2 EpisodeStore + L3 SemanticStore + MemoryMetrics，DB 降级保护）
#11 SSE 注入点（每个 LLM 调用改为 streaming）
```
