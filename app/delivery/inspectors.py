from __future__ import annotations

import ast

_STDLIB_ROOTS = {
    "os", "sys", "json", "re", "time", "datetime", "collections", "typing",
    "abc", "functools", "itertools", "pathlib", "logging", "hashlib",
    "subprocess", "tempfile", "io", "zipfile", "ast", "textwrap", "unittest",
    "math", "random", "base64", "copy", "enum", "dataclasses", "asyncio",
    "http", "urllib", "xml", "html", "csv", "argparse", "configparser",
    "inspect", "operator", "types", "warnings",
}


def _local_roots(code_files: list[dict]) -> set[str]:
    roots = set()
    for file_info in code_files:
        path = file_info.get("path", "").replace("\\", "/")
        if "/" in path:
            roots.add(path.split("/", 1)[0])
        elif path.endswith(".py"):
            roots.add(path[:-3])
    return roots


def extract_imports(code_files: list[dict]) -> list[str]:
    """AST-parse code files to extract third-party imports."""
    third_party = set()
    local_roots = _local_roots(code_files)
    for file_info in code_files:
        content = file_info.get("content", "")
        if not content:
            continue
        try:
            tree = ast.parse(content)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        pkg = alias.name.split(".")[0]
                        if pkg not in _STDLIB_ROOTS and pkg not in local_roots:
                            third_party.add(pkg)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    pkg = node.module.split(".")[0]
                    if pkg not in _STDLIB_ROOTS and pkg not in local_roots:
                        third_party.add(pkg)
        except SyntaxError:
            continue
    return sorted(third_party)


def extract_fastapi_routes(code_files: list[dict]) -> list[dict]:
    """AST-parse code files to extract FastAPI route decorators."""
    routes = []
    http_methods = {"get", "post", "put", "delete", "patch", "options", "head"}
    for file_info in code_files:
        content = file_info.get("content", "")
        filepath = file_info.get("path", "")
        if not content:
            continue
        try:
            tree = ast.parse(content)
            for node in ast.walk(tree):
                if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
                    for decorator in node.decorator_list:
                        method, route_path, router_name = parse_route_decorator(decorator, http_methods)
                        if method:
                            routes.append({
                                "file": filepath,
                                "handler": node.name,
                                "method": method.upper(),
                                "path": route_path,
                                "router": router_name,
                            })
        except SyntaxError:
            continue
    return routes


def parse_route_decorator(decorator: ast.expr, http_methods: set) -> tuple[str | None, str, str]:
    """Parse @app.get('/path'), @router.post('/path'), etc."""
    method = None
    route_path = "/"
    router_name = "app"
    if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute):
        method = decorator.func.attr if decorator.func.attr in http_methods else None
        if isinstance(decorator.func.value, ast.Name):
            router_name = decorator.func.value.id
        elif isinstance(decorator.func.value, ast.Attribute):
            router_name = decorator.func.value.attr
        if decorator.args:
            first_arg = decorator.args[0]
            if isinstance(first_arg, ast.Constant):
                route_path = first_arg.value
    return method, route_path, router_name


def extract_pydantic_models(code_files: list[dict]) -> list[dict]:
    """AST-parse code files to extract Pydantic BaseModel subclasses."""
    models = []
    for file_info in code_files:
        content = file_info.get("content", "")
        filepath = file_info.get("path", "")
        if not content:
            continue
        try:
            tree = ast.parse(content)
            for node in ast.iter_child_nodes(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                for base in node.bases:
                    base_name = None
                    if isinstance(base, ast.Name):
                        base_name = base.id
                    elif isinstance(base, ast.Attribute):
                        base_name = base.attr
                    if base_name and base_name.lower() in ("basemodel", "baseconfig"):
                        fields = []
                        for item in node.body:
                            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                                field_name = item.target.id
                                type_str = "Any"
                                if isinstance(item.annotation, ast.Name):
                                    type_str = item.annotation.id
                                elif isinstance(item.annotation, ast.Subscript):
                                    type_str = ast.unparse(item.annotation)
                                elif isinstance(item.annotation, ast.Constant):
                                    type_str = str(item.annotation.value)
                                fields.append(f"{field_name}: {type_str}")
                        models.append({
                            "name": node.name,
                            "file": filepath,
                            "fields": fields if fields else ["(inherited)"],
                        })
        except SyntaxError:
            continue
    return models

