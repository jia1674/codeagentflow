# Changelog

All notable changes to CodeAgentFlow.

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
