# Changelog

All notable changes to CodeAgentFlow.

## [0.3.0] — 2026-08-11

### 前端迁移：Streamlit → FastAPI + HTMX + Alpine.js + Tailwind CSS

- **移除 Streamlit 依赖**：前端从独立 Streamlit 进程 (:8501) 迁移到 FastAPI 同进程 Jinja2 模板渲染
- **HTMX 2.0**：属性驱动 AJAX 交互 (`hx-get`/`hx-post`/`hx-trigger`/`hx-target`/`hx-swap`)，无需手写 JavaScript
- **Alpine.js 3.x**：轻量响应式状态管理 (`x-data`/`x-show`/`x-model`/`@click`)，替代 `st.session_state`
- **Tailwind CSS 3.x**：原子化 CSS，替代 `style.py` 中的自定义 CSS hack
- **SSE 直连**：`/api/agent/stream/{task_id}` SSE 端点新增标准 `event:` 字段，HTMX SSE extension 直接消费，不再需要 sessionStorage 桥接层
- **ASGITransport**：前端路由通过 `httpx.ASGITransport` 进程内直调 API 端点，零 TCP 开销
- **5 个页面 + 14 个组件**：dashboard、task_create、task_monitor、delivery_view、trust 全部用 Jinja2 模板重写
- **暗色模式**：localStorage 持久化 + 同步脚本消除 FOUC
- **旧前端归档**：`frontend/` 目录保留，Streamlit 代码可独立运行

### 后端改进

- SSE 端点现在发送标准 `event:` 字段（`node_completed`/`snapshot`），兼容 HTMX SSE extension
- 新增 `BACKEND_URL` 环境变量支持（默认 `http://127.0.0.1:8000`）

### 新增文件

- `app/frontend_routes.py` — 前端页面 + HTMX fragment 路由（~380 行）
- `templates/` — 19 个 Jinja2 模板文件
- `static/css/app.css` — DAG 动画、骨架屏、自定义样式
- `static/js/charts.js` — Plotly 图表辅助函数

## [0.2.2] — 2026-07-02

### 人工修正精准路由
- **前端 fix_type 透传**：人工修正面板的“修正类型”下拉现在随 `/api/agent/resume/{task_id}` 一起提交，不再只作为展示控件
- **后端 resume 参数扩展**：`POST /api/agent/resume/{task_id}` 新增 `fix_type`，与 `fix_scope`、`confirmed` 一起驱动恢复路线
- **FixType 目标节点生效**：`security/performance → static_scan`，`logic → code_dev`，`style → code_review`，`coverage/general → unit_test`
- **FixScope 优先级明确**：`test_only` 强制从单测恢复；`doc_only/config/confirmed` 直达 `doc_package`
- **修正指令合并修复**：`correction` 节点保留 API/前端显式传入的 `fix_type/fix_scope`，避免被文本关键词二次解析覆盖
- **Mock resume 对齐**：mock golden/fix/hitl 恢复路线按目标节点补齐预置响应，避免精准路由后响应队列错位

### 验证
- `tests/unit/orchestration/test_graph.py tests/unit/memory/test_episode_store.py`：61 passed
- `tests/unit/agents/test_agent_base.py tests/unit/agents/test_arbitration.py tests/unit/orchestration/test_graph.py`：103 passed
- `tests/integration/test_agent_api.py`：8 passed
- `ruff check --select I,F401 app/agents app/delivery app/orchestration/graph.py tests/unit/...`：passed

### 交付前代码自检
- **Delivery self-check**：`doc_package` 前新增 import 检查、`pytest --collect-only`、依赖清单检查
- **质量门接入**：质量报告新增“交付自检”维度，自检失败会拉低综合评分
- **交付报告入包**：ZIP 新增 `reports/delivery_self_check.md`
- **状态透出**：`GET /api/agent/state/{task_id}` 和 resume 返回体新增 `delivery_self_check`
- **依赖提取修正**：本地包导入（如 `app.*`）不再被误判为 PyPI 依赖
- **冷启动恢复**：EpisodeStore 持久化并恢复 `delivery_self_check`
- **交付 manifest**：ZIP 根目录新增 `manifest.json`，记录版本、文件清单、依赖、测试文件、质量分、自检状态和 Agent 置信度
- **ZIP 后二次验证**：打包后解压校验目录结构、`compileall` 和 `pytest --collect-only`，报告写入 `reports/post_package_verification.md`
- **质量门模式**：新增 `DELIVERY_QUALITY_MODE=warn|block`，生产可在交付自检或 ZIP 后验证失败时阻断交付
- **前端交付预览**：交付物页展示质量分、交付文件数、自检状态、ZIP 后验证状态、文件树和问题摘要

### 结构优化
- **交付模块拆分**：新增 `app/delivery/`，集中放置交付格式化、AST 提取、运行清单生成、manifest、质量门和交付前/ZIP后验证
- **编排职责收敛**：`app/orchestration/graph.py` 移除交付私有辅助函数，`doc_package` 节点改为调用独立 delivery 模块
- **测试入口对齐**：交付相关单元测试直接覆盖 `app.delivery.*` 公共函数，减少对 `AgentOrchestrator` 私有方法的耦合

### Agent Prompt 与输出契约
- **Prompt 版本化**：新增 `config/prompts/*_agent.v1.yaml`，Agent 启动时优先加载外置 v1 prompt，缺失时回退内置 prompt
- **版本追踪**：Agent 实例新增 `prompt_version` 和 `prompt_source`，支持 `CODEAGENTFLOW_PROMPT_VERSION` 环境变量切换版本
- **输出契约强化**：新增 `app/agents/contracts.py`，为 planning/code_dev/unit_test/static_scan/code_review/doc_gen/arbitration 定义 Pydantic 输出契约
- **兼容式校验**：LLM JSON 输出统一校验和默认值补齐；结构错误时写入 `raw` 与 `contract_errors`，供后续仲裁/质量门识别
- **配置对齐**：`config/agents.yaml` 为每个 Agent 标注 `prompt_version: v1`
- **Agent 自检细分**：新增 `app/agents/self_check.py`，按 Agent 角色检查空输出、契约错误、占位实现、测试缺 assert、越界输出等硬问题
- **反馈式重试**：`_execute_agent_with_retry()` 除 429/503/timeout 外，支持把自检失败原因追加到 prompt 后重试；低覆盖、文档不完整等质量问题保留给仲裁/质量门处理
- **能力边界明确**：7 个 v1 prompt 增加“能力边界”约束，运行时自检同步守住关键边界
- **v1 提示词质量增强**：Planning 的 `sub_tasks` 限定为实现任务，CodeDev 强化最小可运行改动，UnitTest 增加 import/回归测试要求，Scan/Review 去重分工，DocGen 追溯 AST 硬事实，Arbitration 输出结构化修复建议和 HITL 阈值
- **公开工作流检查点**：7 个 v1 prompt 增加“公开工作流（不要输出推理过程，只按此执行）”，将任务分类、文件选择、测试映射、证据归并、修复路由等步骤固化为可执行检查点
- **规划/仲裁契约扩展**：Planning 新增 `test_plan/doc_plan`，测试与文档目标不再混入实现子任务；Arbitration 支持结构化 `fix_plan`，并兼容对象/数组形式的 `suggested_fix`
- **修正证据优先级**：`app/correction/context.py` 优先注入 pytest 失败与 Agent 契约错误，再注入高危扫描、评审 must_fix、仲裁建议和交付自检，减少修正 Agent 偏离真实失败点

### 修正 Agent 优化
- **结构化修正上下文**：新增 `app/correction/context.py`，集中生成用户修正指令、失败证据、历史修正、修改边界和验证要求
- **失败证据注入**：修正 prompt 自动携带 `arbitration.suggested_fix/conflicts`、`pytest` 失败、静态扫描问题、评审 `must_fix`、交付自检问题和错误信息
- **修改边界约束**：按目标 Agent 注入不同边界，例如 code_dev 最小 diff、unit_test 只写 pytest、doc_gen 只改文档
- **无效修正升级**：连续修正后代码仍无变化时自动追加 `deadlock` 冲突并升级到 HITL，避免无限 fix_once

## [0.2.1] — 2026-06-30

### 三层记忆系统
- **L2 情节记忆（EpisodeStore）**：PipelineEpisode 持久化全流水线状态（20 个关键字段），支持冷启动恢复
- **L3 语义记忆（SemanticStore）**：跨任务知识复用，自动从交付物提取 pattern/error_fix/architecture，pgvector 向量相似搜索
- **MemoryMetrics**：情节/语义存储可观测性监控
- **DB 降级保护**：所有记忆组件在数据库不可用时自动降级，不影响核心流水线

### WebSocket 实时推送
- **EventBus**：进程内 pub/sub，per-task asyncio.Queue 事件通道
- **graph.astream 改造**：run() 和 resume() 改为 astream 流式执行，每节点完成即推送事件
- **WebSocket endpoint**：`WS /api/agent/ws/{task_id}` — 实时推送 node_completed 事件 + 连接时快照
- **前端混合模式**：WebSocket 实时更新为主 + 3s 降级轮询，含连接状态指示器

### 增量修正路由
- **FixScope 扩展**：FULL / TEST_ONLY / DOC_ONLY / CONFIG（删除 TARGETED）
- **快速通道**：DOC_ONLY/CONFIG 直达 doc_package（跳过 unit_test→scan‖review→arbitration 全链路）
- **前端下拉 4 选项**：全量重跑 / 仅重新测试 / 仅更新文档 / 仅配置变更

### RAG 端到端集成
- planning 节点：RAG 检索相似历史需求 → 参考其拆解结构
- code_dev 节点：RAG 检索相似代码片段 → 注入为 few-shot 上下文
- doc_package 节点：自动将产物 chunk + embed + index 写入知识库
- Embedding 多 Provider：阿里云 DashScope text-embedding-v3 / OpenAI / 本地 BGE-M3
- Reranker：RRF 零成本融合 + Cross-encoder / LLM 可选
- pgvector HNSW 索引 (vector_cosine_ops, m=16, ef_construction=64)

### 修复与优化
- **to_state_dict 完整状态恢复**：从 _PERSIST_KEYS 6 个扩展到 20 个，恢复全量 Agent 输出
- **resume() 冷启动恢复**：MemorySaver 为空时自动从 EpisodeStore 恢复状态
- **DB-before-LLM 守护**：RAG 注入前检查数据库可用性，防止 mock LLM 响应被消耗
- **语义嵌入实际生成**：SemanticStore 从 RAG embedding provider 获取真实向量，支持余弦距离搜索
- **异步引擎连接超时**：connect_args timeout=3s + command_timeout=5s，快速检测 DB 不可用

## [0.2.0] — 2026-06-29

### 流水线重构 — 修正Agent + 文档打包合并
- **Correction 节点**：统一人工修正入口，替换旧 HITL/fix_once 路由
- **结构化修正指令**：`CorrectionInstruction` (FixType × FixScope × FixAction)，支持定向路由到特定节点
- **修正历史追踪**：`CorrectionRecord` 含修正前后快照 + diff 摘要 + 时间戳
- **DocPackage 节点**：合并旧 doc_gen + package，LLM 文档生成 → 质量评分 → ZIP 打包一线完成
- 智能文档分层（README / API / ADVANCED）+ AST 硬事实注入
- 5 维度质量门（文档完整性/API覆盖度/依赖精度/产出物完整度/安全态势）
- 版本化交付：`exports/{task_id}_v{N}.zip`，含 CHANGELOG + 质量报告 + Dockerfile

### P0 结构缺陷修复
- **测试沙箱执行**：`_run_pytest_sandbox()` — 在临时目录实际运行 pytest，捕获 passed/failed/errors + traceback
- **测试结果注入**：`test_results` 字段传递到 code_review 和 arbitration 的 prompt，形成反馈闭环
- GlobalState 新增 `test_results: dict | None` 字段

### P1 性能与鲁棒性
- **节点并行化**：`static_scan` 和 `code_review` 从串行改为并行 fan-out/fan-in，减少 wall-time ~25%
- **并行冲突解决**：`agent_confidences` 和 `node_timings` 使用 Annotated + `_merge_dicts` reducer
- **LLM 错误自愈**：`_execute_agent_with_retry()` — 瞬时错误（429/503/timeout）自动重试 3 次，指数退避 1s/2s/4s
- 全部 7 个 Agent 节点 + self_debug 已切换为重试包装器

### 前端同步更新
- DAG 可视化：7 节点 → 并行 fork/merge 箭头 (⇉/⇇)，双行卡片展示扫描+评审
- 测试结果卡片：passed/failed/errors/total 四指标展示 + 失败详情 expander
- 耗时图表：并行节点标注 `(并行)` 后缀
- `test_results` 数据通道接入

## [0.1.0] — 2026-06-25

### Phase 1 – 项目骨架
- FastAPI 应用框架 + uvicorn 启动
- PostgreSQL + pgvector 数据模型
- Alembic 迁移框架
- 健康检查端点、配置管理（pydantic-settings）
- 异常体系（5 大类 24 种 AppException）
- TraceID 中间件 + 异常处理中间件

### Phase 2 – 基础设施
- **LLM Manager**：6 厂商 × 21 模型注册表（OpenAI / DeepSeek / 通义千问 / 智谱GLM / Moonshot / Ollama），动态配置切换，fallback 降级链，circuit breaker
- **全链路观测**：ObservationLogger 结构化日志 + trace/span/event 模型

### Phase 3 – Context 四层上下文
- 四层分区存储（Instant / Short / Global / Snapshot）
- 上下文自动压缩引擎（LLM 摘要 + LRU 淘汰）
- 权限路由（Agent Role → 可读写层）
- Prompt 自动注入（根据 Agent 角色 + 指定层）
- 上下文快照持久化

### Phase 4 – Harness 工程框架
- Agent 生命周期管理（Registry + YAML 配置）
- 工具白名单（per-Agent + 模块/路径/关键字/正则拦截）
- 沙箱隔离（Docker 容器 + CPU/内存限制 + AST 安全检查 + SQL Guard + IO 限流器）
- 全局异常拦截器 + 熔断器（fuse_threshold=3）

### Phase 5 – MCP + RAG
- MCP 消息总线（Request/Response/Event 三种消息类型）
- MCP 工具注册中心（tool/list + tool/call）
- RAG 分块器（token 级分块，800 默认 + 150 重叠）
- RAG 索引器（pgvector 向量存储）
- RAG 检索器（语义搜索 + LLM 重排去噪）

### Phase 6 – Agent 编排（核心）
- **7+1 Agent 体系**：PlanningAgent、CodeDevAgent、UnitTestAgent、StaticScanAgent、CodeReviewAgent、DocGenAgent、ArbitrationAgent
- AgentBase：统一 JSON Schema 解析 + 重试（max_retries=2）+ 信任值注入
- **LangGraph 8 节点流水线**：planning → code_dev → unit_test → static_scan → code_review → arbitration → doc_gen (⇄ HITL)
- **V2 增强仲裁算法**：置信度加权投票 × 动态信任衰减（默认 0.7，窗口 5） × 四维冲突检测（需求匹配/多模块一致性/运行时验证/死锁循环） → 三级路由（pass / fix_once / HITL）
- MemorySaver 持久化（per-task_id checkpoint）
- `interrupt_before=["hitl"]` + HITL 恢复机制
- 信任值自动更新（滑动窗口，指数衰减因子 0.9）

### Step 5 – 全链路集成
- **MockLLMProvider**：零网络注入，响应队列 + 调用日志 + 精确失败注入
- **预脚本响应工厂**：9 个工厂函数覆盖黄金/异常/HITL 场景
- **15 个集成测试**：10 流水线（黄金路径/fix_once/HITL/死锁/容错/信任值）+ 5 API（state/trust/run/resume）
- INTEGRATION_REPORT.md：PRD 第 9 章逐条验收签字

### Step 5.B – Streamlit 前端工作台
- **4 页工作台**：任务创建（Mock 选择 + 实时轮询 + DAG 可视化） / 任务监控（DAG 着色 + 耗时柱状图 + 阶段详情） / 交付物查看（7 标签页代码/测试/扫描/文档） / 信任看板
- **设计令牌体系**：indigo 主色调、14px/16px 圆角、Inter 字体
- **7 节点 DAG 卡片**：done (绿色渐变) / active (amber 渐变 + pulse 动画) / pending (灰色) / hitl (蓝色渐变)
- **模型选择面板**：6 厂商下拉 + 模型选择 + API Key 输入
- 后端 Mock API 支持：`?mock=golden|fix|hitl` 三套演示路线
- API Key Header (`X-API-Key`) 替换 URL 查询参数

### Step 5.C – 前端优化与错误系统
- 布局优化：列比例调整、查询栏重构
- **结构化错误系统**：9 种错误码（LLM_API_ERROR / LLM_AUTH_ERROR / LLM_RATE_LIMIT / LLM_TIMEOUT / LLM_CONNECTION_ERROR / LLM_SERVER_ERROR / LLM_ALL_EXHAUSTED / PROVIDER_UNKNOWN / AGENT_ERROR）
- 错误卡片组件：图标 + 中文标签 + 可操作提示 + 阶段标记
- 7 个编排节点全部添加错误守卫 + `error_info` 字段
- 异步流水线提交（`asyncio.create_task` 后台运行，POST 1.5s 内返回）
- MemorySaver 持久化修复（跨 reset 复用 checkpointer）
- HITL 恢复 mock 注入修复（正确 7 响应对齐）
- 按钮风暴修复 × 2 + API Key 安全修复

### Step 6 – 安全加固与交付
- **安全头部中间件**：`X-Content-Type-Options`, `X-Frame-Options`, `HSTS`, `Referrer-Policy`, `Cache-Control`
- **CORS 中间件**：限制为 Streamlit 前端来源
- **速率限制中间件**：10 req/s per IP + endpoint，token bucket 算法
- README.md、CHANGELOG.md、DELIVERY_PACKAGE.md
