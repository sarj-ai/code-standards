import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_FASTAPI_MODULES = frozenset({"fastapi", "fastapi.params", "fastapi.param_functions"})
_MARKERS = ("Depends", "Security")
_BLOCKING_ROOTS = frozenset(
    {"httpx", "open", "os", "pathlib", "psycopg", "requests", "shutil", "socket", "subprocess", "time", "urllib"}
)
_BLOCKING_METHODS = frozenset(
    {
        "commit",
        "execute",
        "fetchall",
        "fetchone",
        "query",
        "read",
        "read_bytes",
        "read_text",
        "recv",
        "scalar",
        "send",
        "sleep",
        "write",
    }
)


@final
class PreferAsyncDependencyMethod(Rule):
    id = "prefer-async-dependency-method"
    code = "SARJ764"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare a FastAPI dependency method async when it does no blocking work.",
        rationale=(
            "FastAPI runs every synchronous dependency in its worker thread pool, so a plain `def` gate that only reads "
            "request state or a pinned flag pays a thread hand-off on each request and competes for the pool's "
            "limited slots; an `async def` dependency runs inline on the event loop."
        ),
        remediation="Declare the method `async def`; keep `def` only for a dependency that blocks, such as file or synchronous network I/O.",
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only methods of the same class passed as `Depends(self.name)` or `Security(self.name)` (positional or "
                "`dependency=self.name`) are checked; module functions are left to Ruff's unused-async rule, which would ask for an await."
            ),
            (
                "Calls into os, pathlib, time, subprocess, socket, shutil, open, requests, httpx, urllib and psycopg "
                "include unambiguous module-level import aliases. Calls with synchronous I/O names such as execute, "
                "query, commit, read and write also keep the dependency synchronous. The check follows same-class "
                "helpers, so inspect other callees before converting the method."
            ),
            "Decorated methods, generators and methods the class also calls directly are skipped.",
            "Test files are excluded.",
        ),
        examples={
            "sync-flag-gate": RuleExample(
                title="A synchronous flag gate on a router",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/routes.py": "from fastapi import APIRouter, Depends, HTTPException\n\n"
                    "class Routes:\n"
                    "    def __init__(self, enabled: bool) -> None:\n"
                    "        self.enabled = enabled\n\n"
                    "    def _require_enabled(self) -> None:\n"
                    "        if not self.enabled:\n"
                    "            raise HTTPException(404)\n\n"
                    "    def build(self) -> APIRouter:\n"
                    "        return APIRouter(dependencies=[Depends(self._require_enabled)])\n"
                },
                focus_path="app/routes.py",
                expected_count=1,
                public=True,
            ),
            "async-flag-gate": RuleExample(
                title="The same gate runs on the event loop",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/routes.py": "from fastapi import APIRouter, Depends, HTTPException\n\n"
                    "class Routes:\n"
                    "    def __init__(self, enabled: bool) -> None:\n"
                    "        self.enabled = enabled\n\n"
                    "    async def _require_enabled(self) -> None:\n"
                    "        if not self.enabled:\n"
                    "            raise HTTPException(404)\n\n"
                    "    def build(self) -> APIRouter:\n"
                    "        return APIRouter(dependencies=[Depends(self._require_enabled)])\n"
                },
                focus_path="app/routes.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if not any(marker in context.symbol_source for marker in _MARKERS):
            return []
        tree = context.tree
        if tree is None or context.generated or is_test_path(context.path):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=method.lineno,
                col=method.col_offset + 1,
                code=self.code,
                message=(
                    f"`{method.name}` is a synchronous FastAPI dependency, so every request runs it in the thread pool. "
                    "No blocking call was found in it: if its callees do no blocking I/O either, declare it `async def`."
                ),
            )
            for method in _sync_dependency_methods(tree, context.imports)
        ]


def _sync_dependency_methods(tree: ast.Module, imports: ImportIndex) -> Iterator[ast.FunctionDef]:
    blocking_roots = _BLOCKING_ROOTS | frozenset(
        name for name, binding in imports.bindings.items() if binding.module.partition(".")[0] in _BLOCKING_ROOTS
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            yield from _class_sync_dependencies(node, imports, blocking_roots)


def _class_sync_dependencies(
    cls: ast.ClassDef, imports: ImportIndex, blocking_roots: frozenset[str]
) -> Iterator[ast.FunctionDef]:
    methods = {item.name: item for item in cls.body if isinstance(item, ast.FunctionDef)}
    refs = _self_references(cls, imports)
    for name in sorted(refs.injected & methods.keys() - refs.called):
        method = methods[name]
        if not (method.decorator_list or _is_generator(method) or _may_block(method, methods, blocking_roots, set())):
            yield method


@dataclass(frozen=True, slots=True)
class _SelfReferences:
    called: frozenset[str]
    injected: frozenset[str]


def _self_references(cls: ast.ClassDef, imports: ImportIndex) -> _SelfReferences:
    nodes = list(_own_nodes(cls))
    return _SelfReferences(
        called=frozenset(name for node in nodes if (name := _self_call(node)) is not None),
        injected=frozenset(name for node in nodes if (name := _self_dependency(node, imports)) is not None),
    )


def _own_nodes(cls: ast.ClassDef) -> Iterator[ast.AST]:
    pending = list(ast.iter_child_nodes(cls))
    while pending:
        node = pending.pop()
        if not isinstance(node, ast.ClassDef):
            yield node
            pending.extend(ast.iter_child_nodes(node))


def _self_dependency(node: ast.AST, imports: ImportIndex) -> str | None:
    if not (
        isinstance(node, ast.Call)
        and any(imports.resolves(node.func, sources=_FASTAPI_MODULES, symbol=marker) for marker in _MARKERS)
    ):
        return None
    target = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "dependency"), None)
    match target:
        case ast.Attribute(value=ast.Name(id="self"), attr=name):
            return name
        case _:
            return None


def _self_call(node: ast.AST) -> str | None:
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Name(id="self"), attr=name)):
            return name
        case _:
            return None


def _is_generator(method: ast.FunctionDef) -> bool:
    return any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in ast.walk(method))


def _may_block(
    method: ast.FunctionDef, methods: dict[str, ast.FunctionDef], blocking_roots: frozenset[str], seen: set[str]
) -> bool:
    seen.add(method.name)
    for node in ast.walk(method):
        if not isinstance(node, ast.Call):
            continue
        if _root(node.func) in blocking_roots or (
            isinstance(node.func, ast.Attribute) and node.func.attr in _BLOCKING_METHODS
        ):
            return True
        helper = _self_call(node)
        if helper in methods and helper not in seen and _may_block(methods[helper], methods, blocking_roots, seen):
            return True
    return False


def _root(node: ast.expr) -> str | None:
    while True:
        match node:
            case ast.Name(id=name):
                return name
            case ast.Attribute(value=value) | ast.Call(func=value) | ast.Subscript(value=value):
                node = value
            case _:
                return None
