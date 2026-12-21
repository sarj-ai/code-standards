import ast
import builtins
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
from sarj_python_lint.rules._ast_position import ast_position
from sarj_python_lint.rules._imports import ABC_SOURCES, TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._suite_flow import control_condition, statement_dominates


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._binding_inventory import BindingInventory
    from sarj_python_lint.rules._imports import ImportIndex


_MIN_DUNDER_LENGTH: Final = 5
_BUILTINS_SOURCES: Final = frozenset({"builtins"})
_BUILTIN_NAMES: Final = frozenset(dir(builtins))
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
        default_level=Severity.ERROR,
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
                "Checks non-dunder methods defined directly on non-local classes inheriting from `abc.ABC`, using "
                "`metaclass=abc.ABCMeta`, or subclassing a same-file ABC class (excluding `Protocol` subclasses) "
                "whose body (after an optional docstring) is a single `raise NotImplementedError` (or "
                "`builtins.NotImplementedError`) without `@abstractmethod`, `@overload`, or `@final`."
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
        ):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=finding.method.lineno,
                col=finding.method.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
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
    methods = _raising_methods(context)
    if not methods:
        return
    parents = context.parents
    classes = [node for node in context.nodes(ast.ClassDef) if not _is_inside_function(node, parents)]
    for node in _abc_classes(classes, context):
        for method in methods.get(node, ()):
            yield _MissingAbstractMethod(owner=node.name, method=method)


def _raising_methods(context: PythonFileContext) -> dict[ast.ClassDef, list[ast.FunctionDef | ast.AsyncFunctionDef]]:
    imports = context.module_imports
    parents = context.parents
    methods: dict[ast.ClassDef, list[ast.FunctionDef | ast.AsyncFunctionDef]] = {}
    for statement in context.nodes(ast.Raise):
        method = parents.get(statement)
        if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) or _is_dunder(method.name):
            continue
        owner = parents.get(method)
        if (
            isinstance(owner, ast.ClassDef)
            and not _has_exempt_decorator(method, imports)
            and _only_raises_not_implemented(method, context)
        ):
            methods.setdefault(owner, []).append(method)
    return methods


def _abc_classes(classes: Sequence[ast.ClassDef], context: PythonFileContext) -> list[ast.ClassDef]:
    imports = context.module_imports
    abc_nodes: set[ast.ClassDef] = set()
    abc_names: set[str] = set()
    for node in sorted(classes, key=lambda cls: cls.lineno):
        if any(_is_protocol_base(base, imports) for base in node.bases):
            continue
        if _is_direct_abc_class(node, imports) or _inherits_local_abc(node, context, abc_nodes, abc_names):
            abc_nodes.add(node)
            abc_names.add(node.name)
    return [node for node in classes if node in abc_nodes]


def _is_direct_abc_class(node: ast.ClassDef, imports: ImportIndex) -> bool:
    if any(imports.resolves(base, sources=ABC_SOURCES, symbol="ABC") for base in node.bases):
        return True
    return any(
        kw.arg == "metaclass" and imports.resolves(kw.value, sources=ABC_SOURCES, symbol="ABCMeta")
        for kw in node.keywords
    )


def _inherits_local_abc(
    node: ast.ClassDef,
    context: PythonFileContext,
    abc_nodes: Collection[ast.ClassDef],
    abc_names: Collection[str],
) -> bool:
    for base in node.bases:
        target = base.value if isinstance(base, ast.Subscript) else base
        if (
            isinstance(target, ast.Name)
            and target.id in abc_names
            and _has_local_abc_binding(node, target.id, context, abc_nodes)
        ):
            return True
    return False


def _has_local_abc_binding(
    node: ast.ClassDef, name: str, context: PythonFileContext, abc_nodes: Collection[ast.ClassDef]
) -> bool:
    inventory = context.binding_inventory
    module = context.tree
    if module is None or inventory.wildcard or name in inventory.external_bindings:
        return False
    parents = context.parents
    class_scope = inventory.scope(node)
    scopes = (class_scope, module) if isinstance(class_scope, ast.ClassDef) else (module,)
    arms = _conditional_arms(node, parents)
    saw_abc = False
    for scope in scopes:
        for binding in _earlier_bindings(name, scope, node.lineno, inventory):
            if arms and not _matches_conditional_arms(binding, arms, parents):
                continue
            if not isinstance(binding, ast.ClassDef) or binding not in abc_nodes:
                return False
            saw_abc = True
            if parents.get(binding) is scope or statement_dominates(binding, node, parents):
                return True
    return saw_abc and name not in _BUILTIN_NAMES


def _earlier_bindings(name: str, scope: ast.AST, line: int, inventory: BindingInventory) -> list[ast.AST]:
    bindings = inventory.bindings.get(scope, {}).get(name, ())
    earlier = (
        binding
        for binding in bindings
        if ast_position(binding, missing=line).line < line
        and not (isinstance(binding, ast.ClassDef) and binding.end_lineno and binding.end_lineno >= line)
    )
    return sorted(earlier, key=lambda binding: ast_position(binding, missing=line), reverse=True)


def _matches_conditional_arms(node: ast.AST, arms: Mapping[ast.If, bool], parents: Mapping[ast.AST, ast.AST]) -> bool:
    return all(arms.get(branch, taken) == taken for branch, taken in _conditional_arms(node, parents).items())


def _conditional_arms(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> dict[ast.If, bool]:
    arms: dict[ast.If, bool] = {}
    while (parent := parents.get(node)) is not None:
        if isinstance(parent, ast.If) and (condition := control_condition(node, parent)) is not None:
            arms[parent] = condition[1]
        node = parent
    return arms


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


def _is_inside_function(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    current = parents.get(node)
    while current is not None:
        if isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
            return True
        current = parents.get(current)
    return False


def _only_raises_not_implemented(method: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    body = method.body
    match body:
        case [ast.Expr(value=ast.Constant(value=str())), *rest]:
            body = rest
        case _:
            pass
    match body:
        case [ast.Raise(exc=error, cause=None | ast.Constant(value=None))] if error is not None:
            target = error.func if isinstance(error, ast.Call) else error
            return _is_not_implemented_error(target, context)
        case _:
            return False


def _is_not_implemented_error(target: ast.expr, context: PythonFileContext) -> bool:
    if context.module_imports.resolves(target, sources=_BUILTINS_SOURCES, symbol="NotImplementedError"):
        return True
    return (
        isinstance(target, ast.Name)
        and target.id == "NotImplementedError"
        and context.imports.builtin_is_unshadowed("NotImplementedError")
    )
