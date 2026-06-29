from __future__ import annotations

import json

# ── "Clean" (pass) responses ──


def planning_pass() -> str:
    return json.dumps({
        "sub_tasks": [
            {
                "task_id": "T1",
                "phase": "数据模型层",
                "description": "使用 Pydantic v2 定义 User(id:int, name:str, email:EmailStr, created_at:datetime) 及 UserCreate(name:str, email:EmailStr)/UserResponse(id:int, name:str, email:str, created_at:datetime) schema。EmailStr 自动校验邮箱格式，created_at 默认值 datetime.now()。",
                "acceptance": "app/models/user.py 存在，UserCreate/UserResponse 类含所有字段类型注解，from pydantic import BaseModel, EmailStr 可用",
                "files_to_create": ["app/models/__init__.py", "app/models/user.py"],
                "files_to_modify": [],
                "key_symbols": ["User", "UserCreate", "UserResponse"],
                "dependencies": [],
                "order": 1,
            },
            {
                "task_id": "T2",
                "phase": "服务层",
                "description": "在 app/services/user_service.py 实现 UserService 类，内部使用 dict[int, User] 内存存储。提供 5 个 async 方法：create_user(data: UserCreate) -> UserResponse（email 重复时 raise HTTPException(409)）、get_user(id: int) -> UserResponse（不存在时 raise HTTPException(404)）、get_users() -> list[UserResponse]、update_user(id: int, data: UserCreate) -> UserResponse、delete_user(id: int) -> None。所有方法含 docstring。",
                "acceptance": "app/services/user_service.py 存在，5 个方法签名完整含 async/类型注解/docstring/HTTPException 映射",
                "files_to_create": ["app/services/__init__.py", "app/services/user_service.py"],
                "files_to_modify": [],
                "key_symbols": ["UserService", "create_user", "get_user", "get_users", "update_user", "delete_user"],
                "dependencies": ["T1"],
                "order": 2,
            },
            {
                "task_id": "T3",
                "phase": "API 路由 + 入口",
                "description": "在 app/api/users.py 创建 FastAPI APIRouter，5 个端点：GET /api/users（调用 get_users）、GET /api/users/{id}（调用 get_user）、POST /api/users（调用 create_user）、PUT /api/users/{id}（调用 update_user）、DELETE /api/users/{id}（调用 delete_user）。使用 Depends() 注入 UserService 实例。在 app/main.py 创建 FastAPI app 并 include_router。添加 HTTPException handler 返回统一 JSON 错误格式。",
                "acceptance": "启动 uvicorn 后 curl POST /api/users 返回 201，curl GET /api/users 返回 200，curl DELETE /api/users/999 返回 404",
                "files_to_create": ["app/api/__init__.py", "app/api/users.py", "app/main.py"],
                "files_to_modify": [],
                "key_symbols": ["router", "list_users", "create_user", "get_user", "update_user", "delete_user"],
                "dependencies": ["T2"],
                "order": 3,
            },
            {
                "task_id": "T4",
                "phase": "单元测试",
                "description": "为 UserService 的 5 个方法编写 pytest 异步测试（pytest-asyncio）。使用 fixtures 初始化 UserService 实例。覆盖正常路径（create+get+delete 全流程）、边界（空 name、重复 email 409）、异常（get/update/delete 不存在用户 404）。每个测试函数命名 test_<method>_<scenario>。",
                "acceptance": "tests/test_user_service.py 存在，至少 8 个测试用例全部通过，覆盖率 > 85%",
                "files_to_create": ["tests/__init__.py", "tests/conftest.py", "tests/test_user_service.py"],
                "files_to_modify": [],
                "key_symbols": ["test_create_user_success", "test_create_user_duplicate_email", "test_get_user_not_found", "test_delete_user_not_found", "test_list_users_empty"],
                "dependencies": ["T2"],
                "order": 4,
            },
        ],
        "tech_stack_guess": "Python 3.11+, FastAPI, Pydantic v2, pytest-asyncio",
        "architecture_notes": "app/models/ (Pydantic schema) → app/services/ (业务逻辑+内存存储) → app/api/ (FastAPI 路由) → app/main.py (应用入口+路由注册)",
        "data_models": ["User(id:int, name:str, email:EmailStr, created_at:datetime)", "UserCreate(name:str, email:EmailStr)", "UserResponse(id:int, name:str, email:str, created_at:datetime)"],
        "api_endpoints": ["GET /api/users", "POST /api/users", "GET /api/users/{id}", "PUT /api/users/{id}", "DELETE /api/users/{id}"],
        "risk_notes": "使用内存 dict 存储，重启丢失数据；email 唯一校验仅在 UserService 层做，未加分布式锁",
        "confidence": 0.90,
    })


def code_dev_pass() -> str:
    """Backward-compat: single-call mock. Prefer per-task functions for new pipeline."""
    return json.dumps({
        "files": [
            {"path": "app/api/users.py", "content": "from fastapi import APIRouter\n\nrouter = APIRouter()\n\n@router.get('/users')\nasync def list_users():\n    return []\n"},
        ],
        "summary": "创建用户列表接口",
        "rag_refs": ["chunk_abc123"],
        "confidence": 0.85,
    })


def code_dev_pass_t1() -> str:
    """T1: 数据模型层 — User Pydantic schemas."""
    return json.dumps({
        "files": [
            {
                "path": "app/models/__init__.py",
                "content": "from app.models.user import User, UserCreate, UserResponse\n\n__all__ = [\"User\", \"UserCreate\", \"UserResponse\"]\n",
            },
            {
                "path": "app/models/user.py",
                "content": (
                    "from datetime import datetime\n\n"
                    "from pydantic import BaseModel, EmailStr\n\n\n"
                    "class User(BaseModel):\n"
                    '    """User domain model."""\n'
                    "    id: int\n"
                    "    name: str\n"
                    "    email: EmailStr\n"
                    "    created_at: datetime\n\n\n"
                    "class UserCreate(BaseModel):\n"
                    '    """Schema for creating a user."""\n'
                    "    name: str\n"
                    "    email: EmailStr\n\n\n"
                    "class UserResponse(BaseModel):\n"
                    '    """Schema for user API responses."""\n'
                    "    id: int\n"
                    "    name: str\n"
                    "    email: EmailStr\n"
                    "    created_at: datetime\n"
                ),
            },
        ],
        "summary": "T1: User Pydantic models (UserCreate/UserResponse)",
        "confidence": 0.92,
    })


def code_dev_pass_t2() -> str:
    """T2: 服务层 — UserService with in-memory dict storage."""
    return json.dumps({
        "files": [
            {
                "path": "app/services/__init__.py",
                "content": "from app.services.user_service import UserService\n\n__all__ = [\"UserService\"]\n",
            },
            {
                "path": "app/services/user_service.py",
                "content": (
                    "from datetime import datetime\n"
                    "from typing import Dict, List, Optional\n\n"
                    "from fastapi import HTTPException\n\n"
                    "from app.models.user import User, UserCreate, UserResponse\n\n\n"
                    "class UserService:\n"
                    '    """User CRUD service backed by in-memory dict storage."""\n\n'
                    "    def __init__(self) -> None:\n"
                    "        self._db: Dict[int, User] = {}\n"
                    "        self._next_id: int = 1\n\n"
                    "    async def create_user(self, data: UserCreate) -> UserResponse:\n"
                    '        """Create a new user. Raises HTTPException(409) on duplicate email."""\n'
                    "        for existing in self._db.values():\n"
                    "            if existing.email == data.email:\n"
                    "                raise HTTPException(status_code=409, detail=\"Email already exists\")\n"
                    "        user = User(\n"
                    "            id=self._next_id,\n"
                    "            name=data.name,\n"
                    "            email=data.email,\n"
                    "            created_at=datetime.now(),\n"
                    "        )\n"
                    "        self._db[user.id] = user\n"
                    "        self._next_id += 1\n"
                    "        return UserResponse(\n"
                    "            id=user.id, name=user.name, email=user.email, created_at=user.created_at\n"
                    "        )\n\n"
                    "    async def get_user(self, uid: int) -> UserResponse:\n"
                    '        """Get a user by ID. Raises HTTPException(404) if not found."""\n'
                    "        user = self._db.get(uid)\n"
                    "        if user is None:\n"
                    "            raise HTTPException(status_code=404, detail=\"User not found\")\n"
                    "        return UserResponse(\n"
                    "            id=user.id, name=user.name, email=user.email, created_at=user.created_at\n"
                    "        )\n\n"
                    "    async def get_users(self) -> List[UserResponse]:\n"
                    '        """Return all users."""\n'
                    "        return [\n"
                    "            UserResponse(\n"
                    "                id=u.id, name=u.name, email=u.email, created_at=u.created_at\n"
                    "            )\n"
                    "            for u in self._db.values()\n"
                    "        ]\n\n"
                    "    async def update_user(self, uid: int, data: UserCreate) -> UserResponse:\n"
                    '        """Update a user. Raises HTTPException(404) if not found."""\n'
                    "        user = self._db.get(uid)\n"
                    "        if user is None:\n"
                    "            raise HTTPException(status_code=404, detail=\"User not found\")\n"
                    "        user.name = data.name\n"
                    "        user.email = data.email\n"
                    "        self._db[uid] = user\n"
                    "        return UserResponse(\n"
                    "            id=user.id, name=user.name, email=user.email, created_at=user.created_at\n"
                    "        )\n\n"
                    "    async def delete_user(self, uid: int) -> None:\n"
                    '        """Delete a user. Raises HTTPException(404) if not found."""\n'
                    "        if uid not in self._db:\n"
                    "            raise HTTPException(status_code=404, detail=\"User not found\")\n"
                    "        del self._db[uid]\n"
                ),
            },
        ],
        "summary": "T2: UserService with 5 async CRUD methods",
        "confidence": 0.90,
    })


def code_dev_pass_t3() -> str:
    """T3: API 路由 + 入口 — FastAPI router and app entry point."""
    return json.dumps({
        "files": [
            {
                "path": "app/api/__init__.py",
                "content": "from app.api.users import router as users_router\n\n__all__ = [\"users_router\"]\n",
            },
            {
                "path": "app/api/users.py",
                "content": (
                    "from fastapi import APIRouter, Depends, HTTPException\n\n"
                    "from app.models.user import UserCreate, UserResponse\n"
                    "from app.services.user_service import UserService\n\n"
                    "router = APIRouter(prefix=\"/api\", tags=[\"users\"])\n\n\n"
                    "def get_service() -> UserService:\n"
                    '    """Dependency injection for UserService."""\n'
                    "    return UserService()\n\n\n"
                    "@router.get(\"/users\", response_model=list[UserResponse])\n"
                    "async def list_users(svc: UserService = Depends(get_service)):\n"
                    '    """List all users."""\n'
                    "    return await svc.get_users()\n\n\n"
                    "@router.post(\"/users\", response_model=UserResponse, status_code=201)\n"
                    "async def create_user(data: UserCreate, svc: UserService = Depends(get_service)):\n"
                    '    """Create a new user."""\n'
                    "    return await svc.create_user(data)\n\n\n"
                    "@router.get(\"/users/{uid}\", response_model=UserResponse)\n"
                    "async def get_user(uid: int, svc: UserService = Depends(get_service)):\n"
                    '    """Get a user by ID."""\n'
                    "    return await svc.get_user(uid)\n\n\n"
                    "@router.put(\"/users/{uid}\", response_model=UserResponse)\n"
                    "async def update_user(uid: int, data: UserCreate, svc: UserService = Depends(get_service)):\n"
                    '    """Update a user by ID."""\n'
                    "    return await svc.update_user(uid, data)\n\n\n"
                    "@router.delete(\"/users/{uid}\", status_code=204)\n"
                    "async def delete_user(uid: int, svc: UserService = Depends(get_service)):\n"
                    '    """Delete a user by ID."""\n'
                    "    await svc.delete_user(uid)\n"
                ),
            },
            {
                "path": "app/main.py",
                "content": (
                    "from fastapi import FastAPI\n\n"
                    "from app.api.users import router as users_router\n\n"
                    'app = FastAPI(title="User CRUD API", version="0.1.0")\n'
                    "app.include_router(users_router)\n\n\n"
                    "@app.get(\"/health\")\n"
                    "async def health() -> dict:\n"
                    '    """Health check endpoint."""\n'
                    '    return {"status": "ok"}\n'
                ),
            },
        ],
        "summary": "T3: FastAPI router (5 endpoints) + app entry point",
        "confidence": 0.91,
    })


def code_dev_pass_t4() -> str:
    """T4: 单元测试 — pytest async tests for UserService."""
    return json.dumps({
        "files": [
            {
                "path": "tests/__init__.py",
                "content": "",
            },
            {
                "path": "tests/conftest.py",
                "content": (
                    "import pytest\n\n"
                    "from app.services.user_service import UserService\n\n\n"
                    "@pytest.fixture\n"
                    "def svc() -> UserService:\n"
                    '    """Provide a fresh UserService instance for each test."""\n'
                    "    return UserService()\n"
                ),
            },
            {
                "path": "tests/test_user_service.py",
                "content": (
                    "import pytest\n"
                    "from fastapi import HTTPException\n\n"
                    "from app.models.user import UserCreate\n"
                    "from app.services.user_service import UserService\n\n\n"
                    "@pytest.mark.asyncio\n"
                    "async def test_create_user_success(svc: UserService) -> None:\n"
                    '    """Creating a user with valid data should succeed."""\n'
                    '    result = await svc.create_user(UserCreate(name="Alice", email="alice@example.com"))\n'
                    '    assert result.name == "Alice"\n'
                    '    assert result.id == 1\n\n\n'
                    "@pytest.mark.asyncio\n"
                    "async def test_create_user_duplicate_email(svc: UserService) -> None:\n"
                    '    """Creating a user with an existing email should raise 409."""\n'
                    '    await svc.create_user(UserCreate(name="Alice", email="alice@example.com"))\n'
                    "    with pytest.raises(HTTPException) as exc:\n"
                    '        await svc.create_user(UserCreate(name="Bob", email="alice@example.com"))\n'
                    "    assert exc.value.status_code == 409\n\n\n"
                    "@pytest.mark.asyncio\n"
                    "async def test_get_user_not_found(svc: UserService) -> None:\n"
                    '    """Getting a non-existent user should raise 404."""\n'
                    "    with pytest.raises(HTTPException) as exc:\n"
                    "        await svc.get_user(999)\n"
                    "    assert exc.value.status_code == 404\n\n\n"
                    "@pytest.mark.asyncio\n"
                    "async def test_delete_user_not_found(svc: UserService) -> None:\n"
                    '    """Deleting a non-existent user should raise 404."""\n'
                    "    with pytest.raises(HTTPException) as exc:\n"
                    "        await svc.delete_user(999)\n"
                    "    assert exc.value.status_code == 404\n\n\n"
                    "@pytest.mark.asyncio\n"
                    "async def test_list_users_empty(svc: UserService) -> None:\n"
                    '    """Listing users on an empty store should return empty list."""\n'
                    "    result = await svc.get_users()\n"
                    "    assert result == []\n\n\n"
                    "@pytest.mark.asyncio\n"
                    "async def test_update_user_success(svc: UserService) -> None:\n"
                    '    """Updating an existing user should succeed."""\n'
                    '    await svc.create_user(UserCreate(name="Alice", email="alice@example.com"))\n'
                    '    result = await svc.update_user(1, UserCreate(name="Bob", email="bob@example.com"))\n'
                    '    assert result.name == "Bob"\n'
                    '    assert result.email == "bob@example.com"\n'
                ),
            },
        ],
        "summary": "T4: pytest async tests — 6 test functions covering CRUD + error paths",
        "confidence": 0.88,
    })


def unit_test_pass() -> str:
    """Realistic pytest tests for UserService CRUD — 9 test functions, all valid Python."""
    test_content = (
        "import pytest\n"
        "from fastapi import HTTPException\n\n"
        "from app.models.user import UserCreate\n"
        "from app.services.user_service import UserService\n\n\n"
        "@pytest.fixture\n"
        "def svc() -> UserService:\n"
        '    """Fresh UserService instance per test."""\n'
        "    return UserService()\n\n\n"
        "@pytest.mark.asyncio\n"
        "async def test_create_user_success(svc: UserService) -> None:\n"
        '    """Valid data should return UserResponse with assigned id."""\n'
        '    result = await svc.create_user(UserCreate(name="Alice", email="alice@example.com"))\n'
        '    assert result.name == "Alice"\n'
        '    assert result.email == "alice@example.com"\n'
        "    assert result.id == 1\n\n\n"
        "@pytest.mark.asyncio\n"
        "async def test_create_user_duplicate_email_raises_409(svc: UserService) -> None:\n"
        '    """Duplicate email should raise HTTPException(409)."""\n'
        '    await svc.create_user(UserCreate(name="Alice", email="dup@example.com"))\n'
        "    with pytest.raises(HTTPException) as exc_info:\n"
        '        await svc.create_user(UserCreate(name="Bob", email="dup@example.com"))\n'
        "    assert exc_info.value.status_code == 409\n\n\n"
        "@pytest.mark.asyncio\n"
        "async def test_get_user_success(svc: UserService) -> None:\n"
        '    """Get by existing id should return UserResponse."""\n'
        '    created = await svc.create_user(UserCreate(name="Alice", email="alice@example.com"))\n'
        "    result = await svc.get_user(created.id)\n"
        "    assert result.id == created.id\n"
        '    assert result.name == "Alice"\n\n\n'
        "@pytest.mark.asyncio\n"
        "async def test_get_user_not_found_raises_404(svc: UserService) -> None:\n"
        '    """Non-existent id should raise HTTPException(404)."""\n'
        "    with pytest.raises(HTTPException) as exc_info:\n"
        "        await svc.get_user(9999)\n"
        "    assert exc_info.value.status_code == 404\n\n\n"
        "@pytest.mark.asyncio\n"
        "async def test_get_users_empty(svc: UserService) -> None:\n"
        '    """Empty store should return empty list."""\n'
        "    result = await svc.get_users()\n"
        "    assert result == []\n\n\n"
        "@pytest.mark.asyncio\n"
        "async def test_get_users_after_create(svc: UserService) -> None:\n"
        '    """After creating two users, get_users should return both."""\n'
        '    await svc.create_user(UserCreate(name="A", email="a@x.com"))\n'
        '    await svc.create_user(UserCreate(name="B", email="b@x.com"))\n'
        "    result = await svc.get_users()\n"
        "    assert len(result) == 2\n\n\n"
        "@pytest.mark.asyncio\n"
        "async def test_update_user_success(svc: UserService) -> None:\n"
        '    """Update existing user should return updated data."""\n'
        '    created = await svc.create_user(UserCreate(name="Old", email="old@example.com"))\n'
        '    result = await svc.update_user(created.id, UserCreate(name="New", email="new@example.com"))\n'
        '    assert result.name == "New"\n'
        '    assert result.email == "new@example.com"\n'
        "    assert result.id == created.id\n\n\n"
        "@pytest.mark.asyncio\n"
        "async def test_update_user_not_found_raises_404(svc: UserService) -> None:\n"
        '    """Updating non-existent user should raise HTTPException(404)."""\n'
        "    with pytest.raises(HTTPException) as exc_info:\n"
        '        await svc.update_user(9999, UserCreate(name="X", email="x@x.com"))\n'
        "    assert exc_info.value.status_code == 404\n\n\n"
        "@pytest.mark.asyncio\n"
        "async def test_delete_user_success(svc: UserService) -> None:\n"
        '    """Delete existing user should remove it from store."""\n'
        '    created = await svc.create_user(UserCreate(name="Alice", email="alice@example.com"))\n'
        "    await svc.delete_user(created.id)\n"
        "    with pytest.raises(HTTPException):\n"
        "        await svc.get_user(created.id)\n\n\n"
        "@pytest.mark.asyncio\n"
        "async def test_delete_user_not_found_raises_404(svc: UserService) -> None:\n"
        '    """Deleting non-existent user should raise HTTPException(404)."""\n'
        "    with pytest.raises(HTTPException) as exc_info:\n"
        "        await svc.delete_user(9999)\n"
        "    assert exc_info.value.status_code == 404\n"
    )
    return json.dumps({
        "tests": [
            {
                "path": "tests/test_user_service.py",
                "content": test_content,
            }
        ],
        "coverage_estimate": 0.92,
        "confidence": 0.91,
    })


def static_scan_clean() -> str:
    return json.dumps({
        "issues": [
            {"file": "app/models/user.py", "line": 5, "rule": "N805", "severity": "info", "message": "Pydantic BaseModel 类的 __init__ 无 self 参数是预期的，非问题"},
            {"file": "app/services/user_service.py", "line": 51, "rule": "T201", "severity": "low", "message": "get_user 方法缺少返回值类型注解"},
        ],
        "summary": "共发现 2 个问题（0 critical, 0 high, 0 medium, 1 low, 1 info），均为非阻塞项",
        "high_severity_count": 0,
        "confidence": 0.88,
    })


def code_review_pass() -> str:
    return json.dumps({
        "reviews": [
            {"file": "app/api/users.py", "line": 5, "dimension": "可维护性", "level": "medium", "comment": "get_service():5 每个端点都通过 Depends(get_service) 创建新 UserService 实例，重复声明 5 次", "suggestion": "将 UserService 改为模块级单例 `_svc = UserService()` 或在 lifespan 事件中初始化"},
            {"file": "app/services/user_service.py", "line": 11, "dimension": "架构设计", "level": "low", "comment": "_db dict 无并发保护，多请求同时 create 可能导致 _next_id 竞争", "suggestion": "可用 asyncio.Lock 保护 _db 写操作"},
        ],
        "must_fix": [],
        "overall_score": 8.4,
        "confidence": 0.78,
    })


def doc_gen_pass() -> str:
    return json.dumps({
        "title": "API 文档",
        "sections": [
            {"heading": "概述", "content": "用户管理接口"},
            {"heading": "接口列表", "content": "GET /api/users", "subsections": [
                {"heading": "GET /api/users", "content": "返回用户列表"}
            ]},
        ],
        "confidence": 0.9,
    })


# ── "Problem" responses (trigger arbitration) ──


def static_scan_vulns() -> str:
    return json.dumps({
        "issues": [
            {"file": "app/api/users.py", "line": 5, "rule": "S101", "severity": "critical", "message": "使用 eval() 执行不可信输入，可导致任意代码执行（RCE）"},
            {"file": "app/api/users.py", "line": 10, "rule": "S102", "severity": "critical", "message": "硬编码密钥: API_KEY='sk-live-xxx'，应使用 os.environ.get('API_KEY') 或密钥管理服务"},
            {"file": "app/api/users.py", "line": 15, "rule": "S103", "severity": "critical", "message": "SQL 注入: 使用 f-string 拼接 user 输入到 SQL 语句，应将参数化查询"},
            {"file": "app/api/users.py", "line": 20, "rule": "S104", "severity": "high", "message": "create_user 端点缺少认证/授权检查，任何人可调用"},
            {"file": "app/api/users.py", "line": 25, "rule": "S105", "severity": "high", "message": "用户输入的 name 字段直接返回给前端，存在 XSS 风险，应使用 HTML 转义"},
        ],
        "summary": "共发现 5 个问题（3 critical, 2 high, 0 medium, 0 low, 0 info）",
        "high_severity_count": 5,
        "confidence": 0.82,
    })


def code_review_must_fix() -> str:
    return json.dumps({
        "reviews": [
            {"file": "app/services/user_service.py", "line": 42, "dimension": "架构设计", "level": "high", "comment": "update_user:42 缺少 email 重复检查，与 create_user 行为不一致。同样 email 可被两个用户使用", "suggestion": "抽取 `_check_email_unique(email: str) -> None` 在 create/update 两处复用"},
        ],
        "must_fix": [
            {"file": "app/services/user_service.py", "line": 42, "level": "critical", "reason": "update_user 未检查 email 重复，与 create_user 行为不一致，存在数据完整性风险"},
            {"file": "app/api/users.py", "line": 8, "level": "high", "reason": "缺少请求参数服务端校验（name 可为空、email 格式仅靠 Pydantic），需添加显式校验"},
        ],
        "overall_score": 3.2,
        "confidence": 0.75,
    })


def unit_test_low_coverage() -> str:
    return json.dumps({
        "tests": [],
        "coverage_estimate": 0.2,
        "confidence": 0.5,
    })


def code_dev_low_confidence() -> str:
    return json.dumps({
        "files": [{"path": "app/api/broken.py", "content": "eval(input())"}],
        "summary": "不确定的代码",
        "rag_refs": [],
        "confidence": 0.3,
    })


# ── Convenience: full clean pipeline response set ──


def clean_pipeline_responses() -> list[tuple[str, dict]]:
    """Returns pre-built (content, usage) tuples for a complete clean run."""
    jsons = [
        planning_pass(),
        code_dev_pass_t1(), code_dev_pass_t2(), code_dev_pass_t3(), code_dev_pass_t4(),
        unit_test_pass(),
        static_scan_clean(),
        code_review_pass(),
        doc_gen_pass(),
    ]
    return [(js, {"input_tokens": 10, "output_tokens": len(js) // 4}) for js in jsons]
