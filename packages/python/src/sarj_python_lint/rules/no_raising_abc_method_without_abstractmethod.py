import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._imports import ABC_SOURCES, TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_MIN_DUNDER_LENGTH: Final = 5
_ABSTRACT_DECORATORS: Final = frozenset(
    {"abstractmethod", "abstractproperty", "abstractclassmethod", "abstractstaticmethod"}
)
_EXEMPT_TYPING_DECORATORS: Final = frozenset({"overload", "final"})
_PATH: Final = "app/ports/store.py"
_BAD: Final = (
    "from abc import ABC, abstractmethod\n\n\nclass DocumentStore(ABC):\n"
    "    @abstractmethod\n"
    "    async def get(self, document_id: str) -> str: ...\n\n"
    "    async def delete(self, document_id: str) -> None:\n"
    "        raise NotImplementedError\n"
)
_GOOD: Final = (
    "from abc import ABC, abstractmethod\n\n\nclass DocumentStore(ABC):\n"
    "    @abstractmethod\n"
    "    async def get(self, document_id: str) -> str: ...\n\n"
    "    @abstractmethod\n"
    "    async def delete(self, document_id: str) -> None: ...\n"
)
_MESSAGE: Final = (
    "ABC method `{owner}.{method}` raises NotImplementedError without `@abstractmethod`; "
    "decorate it with `@abstractmethod` so incomplete subclasses fail at instantiation instead of at call time."
)


@dataclass(frozen=True, slots=True)
class _MissingAbstractMethod:
    owner: str
    method: ast.FunctionDef | ast.AsyncFunctionDef


@final
class NoRaisingAbcMethodWithoutAbstractmethod(Rule):
    id = "no-raising-abc-method-without-abstractmethod"
    code = "SARJ759"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Decorate raising NotImplementedError stubs on ABC classes with `@abstractmethod`.",
        rationale=(
            "A method on an `abc.ABC` class whose body only raises `NotImplementedError` without `@abstractmethod` "
            "looks like a required contract operation, but Python allows subclasses to omit it and only fails at call time."
        ),
        remediation=(
            "Add `@abstractmethod` (from `abc`) to the method so incomplete subclasses fail immediately at "
            "instantiation, or implement a real default behavior if subclasses are intentionally allowed to skip it."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks non-dunder methods defined directly on non-local classes inheriting from `abc.ABC` or using "
                "`metaclass=abc.ABCMeta` (excluding `Protocol` subclasses) whose body (after an optional docstring) is "
                "a single `raise NotImplementedError` without `@abstractmethod`, `@overload`, or `@final`."
            ),
            "Test files and test support modules are excluded.",
        ),
        examples={
            "raising-abc-stub-missing-abstractmethod": RuleExample(
                title="ABC method raises NotImplementedError without @abstractmethod",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "abc-method-with-abstractmethod": RuleExample(
                title="ABC method is decorated with @abstractmethod",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or _is_skipped_path(context.path)
            or "NotImplementedError" not in context.symbol_source
            or not context.imports.builtin_is_unshadowed("NotImplementedError")
        ):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=finding.method.lineno,
                col=finding.method.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=_MESSAGE.format(owner=finding.owner, method=finding.method.name),
            )
            for finding in _findings(context)
            if not _is_suppressed(finding.method, context, self.code)
        ]


def _is_skipped_path(path: Path) -> bool:
    return is_test_path(path) or is_test_support_path(path)


def _is_suppressed(method: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext, code: str) -> bool:
    start_line = min((decorator.lineno for decorator in method.decorator_list), default=method.lineno)
    return any(context.suppressions.is_suppressed(line, code) for line in range(start_line, method.lineno + 1))


def _findings(context: PythonFileContext) -> Iterator[_MissingAbstractMethod]:
    imports = context.module_imports
    parents = context.parents
    for node in context.nodes(ast.ClassDef):
        if _is_inside_function(node, parents) or not _is_abc_class(node, imports):
            continue
        for item in node.body:
            if (
                isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
                and not _is_dunder(item.name)
                and not _has_exempt_decorator(item, imports)
                and _only_raises_not_implemented(item)
            ):
                yield _MissingAbstractMethod(owner=node.name, method=item)


def _is_inside_function(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    current = parents.get(node)
    while current is not None:
        if isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
            return True
        current = parents.get(current)
    return False


def _is_abc_class(node: ast.ClassDef, imports: ImportIndex) -> bool:
    if any(_is_protocol_base(base, imports) for base in node.bases):
        return False
    if any(imports.resolves(base, sources=ABC_SOURCES, symbol="ABC") for base in node.bases):
        return True
    return any(
        kw.arg == "metaclass" and imports.resolves(kw.value, sources=ABC_SOURCES, symbol="ABCMeta")
        for kw in node.keywords
    )


def _is_protocol_base(base: ast.expr, imports: ImportIndex) -> bool:
    target = base.value if isinstance(base, ast.Subscript) else base
    return imports.resolves(target, sources=TYPING_SOURCES, symbol="Protocol")


def _is_dunder(name: str) -> bool:
    return len(name) >= _MIN_DUNDER_LENGTH and name.startswith("__") and name.endswith("__")


def _has_exempt_decorator(method: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> bool:
    return any(
        any(imports.resolves(decorator, sources=ABC_SOURCES, symbol=symbol) for symbol in _ABSTRACT_DECORATORS)
        or any(
            imports.resolves(decorator, sources=TYPING_SOURCES, symbol=symbol) for symbol in _EXEMPT_TYPING_DECORATORS
        )
        for decorator in method.decorator_list
    )


def _only_raises_not_implemented(method: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    body = method.body
    match body:
        case [ast.Expr(value=ast.Constant(value=str())), *rest]:
            body = rest
        case _:
            pass
    match body:
        case [
            ast.Raise(
                exc=ast.Name(id="NotImplementedError") | ast.Call(func=ast.Name(id="NotImplementedError")),
                cause=None,
            )
        ]:
            return True
        case _:
            return False
