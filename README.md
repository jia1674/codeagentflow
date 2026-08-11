# CodeAgentFlow

研发自动化多 Agent 协同系统 — 由 7 个 AI Agent 组成的自动化软件研发流水线，覆盖从需求规划到版本化交付的完整闭环。

## 架构概览

```
                  HTMX 前端 (同进程 :8000)
                  Jinja2 + Alpine.js + Tailwind CSS
                       │  SSE 直连 / HTMX AJAX
                       ▼
             FastAPI 统一网关 (:8000)
                       │
   ┌───────────────────┼───────────────────┐
   ▼                   ▼                   ▼
┌──────────┐      ┌──────────┐        ┌──────────┐
│ Context  │      │ LangGraph│        │  Harness │
│ 四层上下文│◄────►│ 编排引擎  │◄──────►│ 沙箱/熔断 │
└──────────┘      └──────────┘        └──────────┘
                       │
   ┌───────────────────┼───────────────────┐
   ▼           ▼       ▼       ▼           ▼
Planning    CodeDev   UnitTest  StaticScan  CodeReview
   │           │       │       ‖(并行)    │
   └───────────┴───┬───┴────────┬─────────┘
                   ▼            │
              Arbitration ◄─────┘
                   │
                   ▼
              Correction ◄── 人工修正介入
         /        |             \
confirmed  doc_only/config   full/test_only
   │              │                │
   ▼              ▼                ▼
DocPackage     DocPackage     FixType 精准路由
                                 │
              ┌──────────────────┼──────────────────┐
              ▼                  ▼                  ▼
           CodeDev           UnitTest          StaticScan/Review
              │                  │                  │
              └──────────────────┴──────────────────┘
   .zip 版本化交付  →  Arbitration → ...

**7 节点流水线**：`规划 → 编码 → 单测 → 扫描‖评审(并行) → 仲裁 → 修正(人工) → 交付`

**核心特性**：
- **SSE 实时推送**：流水线进度通过 Server-Sent Events 直推前端 HTMX，DAG 可视化、统计卡片、HITL 面板实时更新
- 置信度加权 × 动态信任衰减 × 四维冲突检测 → 统一人工修正节点
- **4 种 FixScope + 6 种 FixType 精准路由**：全量修正按 security/logic/style/performance/coverage/general 跳转到最相关节点；test_only 强制重测；doc_only/config 直达交付
- 单元测试**实际执行**（pytest 沙箱），非仅 AST 语法门
- 交付前**代码自检 + ZIP 后验证**：import 检查、`pytest --collect-only`、依赖清单检查、解包后 `compileall/pytest collect`，报告写入 ZIP
- 静态扫描 & 代码评审**并行执行**，减少 wall-time ~25%
- LLM 瞬时错误**自动重试**（429/503/timeout，指数退避 3 次）
- Agent 输出**角色自检 + 反馈式重试**：按 planning/code_dev/unit_test/static_scan/code_review/doc_gen/arbitration 分角色校验输出边界，明显坏格式、占位实现、越界输出会带自检反馈重试
- Agent Prompt **版本化/公开工作流/职责边界强化**：`config/prompts/*_agent.v1.yaml` 外置管理，支持 `CODEAGENTFLOW_PROMPT_VERSION` 切换；7 个 Agent 均内置公开检查点，Planning 输出 `test_plan/doc_plan`，Arbitration 支持结构化 `fix_plan`
- 修正指令**结构化解析与证据注入**（6 种 FixType × 4 种 FixScope × 修正历史追踪 × 失败证据 × 修改边界）
- 版本化交付（`_v{N}.zip`，含 `manifest.json`、CHANGELOG、质量评分、Dockerfile、交付验证报告）
- **CI/CD 自动化**：GitHub Actions（ruff + pytest + pip-audit）
- **三层记忆系统**：L2 情节记忆（PipelineEpisode 持久化，流水线状态恢复）+ L3 语义记忆（跨任务知识复用，自动从交付物提取），DB 不可用时自动降级

## 快速开始

> **环境要求**：Python 3.11+、Docker Compose v2、PostgreSQL 16（Docker 部署自动提供）

### Docker Compose（推荐）

```bash
cp .env.example .env
# 编辑 .env，至少配置一个 LLM API Key
docker compose -f docker/docker-compose.yml up -d
```

服务启动后：
- 后端 API 文档：http://localhost:8000/docs
- 前端工作台：http://localhost:8000/dashboard

### 本地开发

```bash
python -m venv .venv && source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

前端已与后端合并为单进程 — 直接访问 http://localhost:8000/dashboard 即可使用完整工作台，无需额外启动 Streamlit。

### Mock 演示模式

无需配置任何 LLM API Key，使用预脚本响应跑通完整流水线：

```bash
# golden — 全部通过
curl -X POST "http://localhost:8000/api/agent/run/demo1?requirement=用户登录模块&mock=golden"

# fix — 仲裁判定修复后通过
curl -X POST "http://localhost:8000/api/agent/run/demo2?requirement=支付模块&mock=fix"

# hitl — 触发人工介入
curl -X POST "http://localhost:8000/api/agent/run/demo3?requirement=数据导出&mock=hitl"
```

前端选择 "Mock 演示模式" 即可体验三种演示路线。

## 技术栈

| 层 | 技术 |
|---|------|
| Web 框架 | FastAPI 0.111+ |
| 前端 | Jinja2 + HTMX 2.0 + Alpine.js 3.x + Tailwind CSS 3.x |
| Agent 编排 | LangGraph 0.1+ |
| LLM 底座 | OpenAI / DeepSeek / 通义千问 / 智谱GLM / Moonshot / Ollama |
| 数据库 | PostgreSQL 16 + pgvector |
| 静态分析 | Ruff 0.5+ |
| 部署 | Docker Compose |
| CI/CD | GitHub Actions（ruff + pytest + pip-audit） |
| 测试 | pytest 9.0+ + pytest-asyncio（325 tests，302 unit + 23 integration） |

## 配置

复制 `.env.example` 为 `.env`：

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `OPENAI_API_KEY` | OpenAI API 密钥 | — |
| `DEEPSEEK_API_KEY` | DeepSeek API 密钥 | — |
| `OLLAMA_BASE_URL` | 本地 Ollama 地址 | `http://ollama:11434/v1` |
| `BACKEND_URL` | 后端 API 地址（前端用） | `http://localhost:8000` |
| `DATABASE_URL` | PostgreSQL 连接串 | `postgresql+asyncpg://...` |
| `LOG_LEVEL` | 日志级别 | `INFO` |

## API 端点

### 后端 API

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/health` | 健康检查 |
| `GET` | `/api/agent/models` | 可用 LLM 模型列表 |
| `POST` | `/api/agent/run/{task_id}` | 启动流水线（异步后台执行） |
| `GET` | `/api/agent/state/{task_id}` | 查询任务状态（含 test_results、delivery_self_check、package_version） |
| `GET` | `/api/agent/stream/{task_id}` | SSE 实时事件流（HTMX 消费） |
| `POST` | `/api/agent/resume/{task_id}` | 人工修正介入（支持 `fix_type` + `fix_scope` + `confirmed`） |
| `GET` | `/api/agent/trust-scores` | Agent 信任分数 |
| `GET` | `/api/agent/package/{task_id}/versions` | 查询版本化交付物列表 |
| `GET` | `/api/agent/download/{task_id}` | 下载交付物 ZIP（支持 `?version=N`） |
| `WS` | `/api/agent/ws/{task_id}` | WebSocket 实时事件流 |
| `GET` | `/docs` | OpenAPI 交互文档 |

### 前端页面

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/dashboard` | 项目总览仪表盘 |
| `GET` | `/tasks/create` | 任务创建 + 实时监控 |
| `GET` | `/tasks` | 任务监控查询 |
| `GET` | `/tasks/{task_id}` | 指定任务监控 |
| `GET` | `/delivery` | 交付物查看 |
| `GET` | `/trust` | Agent 信任看板 |
| `POST` | `/tasks/run` | 提交任务创建表单 |

## 项目结构

```
codeagentflow/
├── .github/workflows/    # CI/CD 流水线（ruff + pytest + pip-audit）
├── app/
│   ├── api/              # FastAPI 路由层（含 WebSocket endpoint）
│   ├── core/             # 配置、中间件、依赖注入、EventBus
│   ├── orchestration/    # LangGraph 编排引擎（7 节点 + FixScope/FixType 修正路由）
│   ├── correction/       # 修正上下文、失败证据优先级、修改边界和收敛保护
│   ├── delivery/         # 交付打包辅助、manifest、质量门、交付前/ZIP后验证
│   ├── agents/           # Agent 实现（Prompt 加载 + 输出契约/自检 + Arbitration）
│   ├── llm/              # LLM 管理器（6 厂商 × 21 模型）
│   ├── context/          # 四层上下文管理（压缩/注入/权限）
│   ├── harness/          # 沙箱、熔断、工具白名单
│   ├── mcp/              # MCP 消息总线 + 工具注册
│   ├── memory/           # 三层记忆系统（EpisodeStore/SemanticStore/Metrics）
│   ├── models/           # ORM 模型（含 PipelineEpisode/SemanticMemory）
│   ├── rag/              # RAG 分块(AST)/索引(多Provider)/检索(RRF Rerank)
│   └── observability/    # 全链路日志/追踪
├── frontend/
│   └── app.py            # Streamlit 工作台（已归档，新前端见 templates/）
├── templates/            # Jinja2 模板（HTMX + Alpine.js 前端）
│   ├── base.html         # 根布局（暗色模式、CDN）
│   ├── pages/            # 5 个页面模板
│   └── partials/         # 14 个可复用组件/片段
├── static/               # 静态资源
│   ├── css/app.css       # DAG 动画、骨架屏、自定义样式
│   └── js/charts.js      # Plotly 图表辅助函数
├── tests/
│   ├── unit/             # 单元测试（302 tests）
│   ├── integration/      # 集成测试（23 tests）
│   └── fakes/            # Mock LLM 基础设施
├── docker/               # Dockerfile × 2 + Compose
├── config/               # Agent/Tools/LLM YAML 配置
│   └── prompts/          # Agent Prompt 版本文件（*.v1.yaml）
├── requirements.txt      # 开发依赖（>= 范围）
└── requirements-lock.txt # 精确版本锁定（可重现构建）
```

## 测试

```bash
# 单元测试（无需数据库）
pytest tests/unit/ -o "addopts=" -v

# 全链路集成测试（Mock LLM，无需数据库）
pytest tests/integration/test_pipeline.py tests/integration/test_agent_api.py -o "addopts=" -v

# 全部测试（需要 PostgreSQL）
pytest -v
```

## 安全

- **API Key** 通过 `X-API-Key` Header 传递，不在 URL 中暴露
- **CORS** 限制为 localhost:8501（同源前端不需要跨域）
- **速率限制** 10 req/s per IP + endpoint
- **安全响应头**：`X-Content-Type-Options`, `X-Frame-Options`, `HSTS`, `Referrer-Policy`
- **工具白名单**：各 Agent 独立工具授权，未授权工具拦截执行
- **沙箱隔离**：代码执行使用 Docker 容器沙箱 + CPU/内存限制
- **输入校验**：Pydantic v2 严格模式 + FastAPI 参数验证

## 许可

MIT
