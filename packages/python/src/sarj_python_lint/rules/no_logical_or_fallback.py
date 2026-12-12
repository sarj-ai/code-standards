import ast
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_FALSY_SCALARS: Final = frozenset({"builtins.int", "builtins.float", "builtins.bool", "decimal.Decimal"})
_DECIMAL_SOURCES: Final = frozenset({"decimal"})
_TYPING_SOURCES: Final = frozenset({"typing", "typing_extensions"})
_UNWRAPPED_TYPING: Final = frozenset({"Annotated", "Final", "Required", "NotRequired", "ReadOnly"})
_BINARY_OPERANDS: Final = 2
_FALSY_LABELS: Final = {"int": "`0`", "float": "`0.0`", "Decimal": "`Decimal(0)`", "bool": "`False`"}

_BAD = """\
def resolve_timeout(within: float | None, default_seconds: float) -> float:
    return within or default_seconds
"""

_GOOD = """\
def resolve_timeout(within: float | None, default_seconds: float) -> float:
    return default_seconds if within is None else within
"""


@final
class NoLogicalOrFallback(Rule):
    id = "no-logical-or-fallback"
    code = "SARJ729"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Avoid logical-or fallbacks on optional numeric or boolean values.",
        rationale=(
            "Using `x or default` when `x` is `int | None`, `float | None`, `Decimal | None`, or `bool | None` "
            "treats legitimate falsy values (`0`, `0.0`, `Decimal(0)`, `False`) as missing and silently replaces "
            "them with the fallback."
        ),
        remediation=(
            "Check for `None` explicitly with `default if x is None else x` so explicit zero or `False` values "
            "are preserved."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks `or` expressions whose left operand is a name or attribute statically annotated in the file "
                "as an optional `int`, `float`, `Decimal`, or `bool` (including `Optional[...]`, `T | None`, "
                "`Annotated[...]`, and same-file type aliases)."
            ),
            (
                "Skips boolean predicate contexts (`if`, `while`, `assert`, ternary conditions, `not`, `and`, "
                "comprehension filters, and `bool(...)`), literal falsy-identity fallbacks such as `x or 0` or "
                "`flag or False`, and direct boolean disjunction returns from `-> bool` functions."
            ),
            "No automatic fix is provided because changing `or` to `is None` alters behavior when zero or `False` was intended to fall through.",
            "Tests, test support, and generated files are excluded.",
        ),
        examples={
            "falsy-zero-timeout-fallback": RuleExample(
                title="Logical or silently drops a 0.0 timeout override",
                outcome=ExampleOutcome.MATCH,
                files={"app/timeouts.py": _BAD},
                focus_path="app/timeouts.py",
                expected_count=1,
                public=True,
            ),
            "explicit-none-timeout-fallback": RuleExample(
                title="Explicit None check preserves 0.0 overrides",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/timeouts.py": _GOOD},
                focus_path="app/timeouts.py",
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
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        or_nodes = [
            node
            for node in context.nodes(ast.BoolOp)
            if isinstance(node.op, ast.Or) and len(node.values) >= _BINARY_OPERANDS
        ]
        if not or_nodes:
            return []
        type_index = _AnnotationIndex(context)
        findings = [
            diagnostic
            for node in or_nodes
            if (diagnostic := self._check_or_node(node, type_index, context)) is not None
        ]
        return sorted(findings, key=lambda item: (item.line, item.col))

    def _check_or_node(
        self, node: ast.BoolOp, type_index: _AnnotationIndex, context: PythonFileContext
    ) -> Diagnostic | None:
        if (
            isinstance(context.parents.get(node), ast.BoolOp)
            or _in_predicate_context(node, context)
            or context.suppressions.is_suppressed(node.lineno, self.code)
        ):
            return None
        lhs = node.values[0]
        if (scalar_kind := type_index.optional_scalar_kind(lhs, node)) is None:
            return None
        if len(node.values) == _BINARY_OPERANDS and _is_falsy_identity(node.values[1], scalar_kind, context):
            return None
        if scalar_kind == "bool" and _is_bool_return_disjunction(node, context):
            return None
        lhs_text = ast.unparse(lhs)
        rhs_text = ast.unparse(node.values[1]) if len(node.values) == _BINARY_OPERANDS else "default"
        return Diagnostic(
            path=context.path,
            line=node.lineno,
            col=node.col_offset + 1,
            code=self.code,
            severity=Severity.WARNING,
            message=(
                f"`{lhs_text} or ...` treats falsy {_FALSY_LABELS[scalar_kind]} as missing on optional "
                f"`{scalar_kind}`; use `{rhs_text} if {lhs_text} is None else {lhs_text}` to fall back only on `None`."
            ),
        )


@final
class _AnnotationIndex:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._class_fields: dict[str, dict[str, str]] = {}
        self._class_node_fields: dict[ast.ClassDef, dict[str, str]] = {}
        self._module_vars: dict[str, str] = {}
        self._function_vars: dict[ast.FunctionDef | ast.AsyncFunctionDef, dict[str, str]] = {}
        self._function_class_types: dict[ast.FunctionDef | ast.AsyncFunctionDef, dict[str, str]] = {}
        self._index_module()

    def _index_module(self) -> None:
        if self._context.tree is None:
            return
        self._module_vars = _collect_optional_scalars(self._context.tree.body, self._context)
        for cls in self._context.nodes(ast.ClassDef):
            if fields := _collect_optional_scalars(cls.body, self._context):
                self._class_fields[cls.name] = fields
                self._class_node_fields[cls] = fields

    def optional_scalar_kind(self, expr: ast.expr, at: ast.AST) -> str | None:
        enclosing = _owning_function(at, self._context)
        match expr:
            case ast.Name(id=name):
                if enclosing is not None:
                    fn_vars = self._ensure_function(enclosing)
                    if name in fn_vars:
                        return fn_vars[name]
                    if name in self._context.binding_inventory.bindings.get(enclosing, {}):
                        return None
                return self._module_vars.get(name)
            case ast.Attribute(value=ast.Name(id=receiver), attr=attr):
                if enclosing is None:
                    return None
                self._ensure_function(enclosing)
                if receiver == "self":
                    owner = self._context.parents.get(enclosing)
                    if isinstance(owner, ast.ClassDef):
                        return self._class_node_fields.get(owner, {}).get(attr)
                    return None
                if (cls_name := self._function_class_types.get(enclosing, {}).get(receiver)) is not None:
                    return self._class_fields.get(cls_name, {}).get(attr)
                return None
            case _:
                return None

    def _ensure_function(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, str]:
        if fn in self._function_vars:
            return self._function_vars[fn]
        scalar_vars: dict[str, str] = {}
        class_types: dict[str, str] = {}
        for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
            if arg.annotation is None:
                continue
            kind = _optional_scalar_annotation(arg.annotation, self._context)
            if kind is not None:
                scalar_vars[arg.arg] = kind
            elif (cls_name := _simple_class_name(arg.annotation)) is not None:
                class_types[arg.arg] = cls_name
        for stmt in fn.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                kind = _optional_scalar_annotation(stmt.annotation, self._context)
                if kind is not None:
                    scalar_vars[stmt.target.id] = kind
                elif (cls_name := _simple_class_name(stmt.annotation)) is not None:
                    class_types[stmt.target.id] = cls_name
        self._function_vars[fn] = scalar_vars
        self._function_class_types[fn] = class_types
        return scalar_vars


def _collect_optional_scalars(body: list[ast.stmt], context: PythonFileContext) -> dict[str, str]:
    found: dict[str, str] = {}
    for stmt in body:
        if (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and (kind := _optional_scalar_annotation(stmt.annotation, context)) is not None
        ):
            found[stmt.target.id] = kind
    return found


def _optional_scalar_annotation(annotation: ast.expr, context: PythonFileContext) -> str | None:
    if (resolved := context.annotation_semantics.resolve_alias(annotation)) is None:
        return None
    has_none = False
    scalar_kinds: set[str] = set()
    pending: list[ast.expr] = [resolved]
    seen_aliases: set[str] = set()
    while pending:
        if (node := context.annotation_semantics.parse(pending.pop())) is None:
            return None
        if (step := _step_annotation_node(node, context, seen_aliases)) is None:
            return None
        adds_none, more, scalar = step
        has_none = has_none or adds_none
        pending.extend(more)
        if scalar is not None:
            scalar_kinds.add(scalar)
    return _choose_scalar_kind(scalar_kinds) if has_none else None


def _step_annotation_node(
    node: ast.expr, context: PythonFileContext, seen_aliases: set[str]
) -> tuple[bool, list[ast.expr], str | None] | None:
    match node:
        case ast.Name(id=alias) if alias in context.annotation_semantics.aliases:
            if alias in seen_aliases:
                return None
            seen_aliases.add(alias)
            return False, [context.annotation_semantics.aliases[alias]], None
        case ast.Constant(value=None):
            return True, [], None
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return False, [right, left], None
        case ast.Subscript():
            if (expanded := _expand_typing_subscript(node, context)) is None:
                return None
            adds_none, items = expanded
            return adds_none, items, None
        case _:
            qualified = _qualified_scalar(node, context)
            if qualified not in _FALSY_SCALARS:
                return None
            return False, [], qualified.rsplit(".", 1)[-1]


def _expand_typing_subscript(node: ast.Subscript, context: PythonFileContext) -> tuple[bool, list[ast.expr]] | None:
    wrapper = context.module_imports.resolved_symbol(node.value, sources=_TYPING_SOURCES)
    if wrapper == "Optional":
        return True, [node.slice]
    if wrapper == "Union":
        items = list(reversed(node.slice.elts)) if isinstance(node.slice, ast.Tuple) else [node.slice]
        return False, items
    if wrapper in _UNWRAPPED_TYPING:
        first = node.slice.elts[0] if isinstance(node.slice, ast.Tuple) and node.slice.elts else node.slice
        return False, [first]
    return None


def _choose_scalar_kind(scalar_kinds: set[str]) -> str | None:
    return next((candidate for candidate in ("Decimal", "float", "int", "bool") if candidate in scalar_kinds), None)


def _qualified_scalar(node: ast.expr, context: PythonFileContext) -> str | None:
    if isinstance(node, ast.Name) and context.module_imports.builtin_is_unshadowed(node.id):
        return f"builtins.{node.id}"
    return context.module_imports.resolved_qualified_name(node)


def _simple_class_name(annotation: ast.expr) -> str | None:
    if isinstance(annotation, ast.Name):
        return annotation.id
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        name = annotation.value.strip()
        if name.isidentifier():
            return name
    return None


def _owning_function(node: ast.AST, context: PythonFileContext) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    scope = context.binding_inventory.scope(node)
    while scope is not None and not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        scope = context.binding_inventory.scope(scope)
    return scope if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) else None


def _in_predicate_context(node: ast.BoolOp, context: PythonFileContext) -> bool:
    current: ast.AST = node
    while (parent := context.parents.get(current)) is not None:
        match parent:
            case ast.BoolOp(op=ast.Or()):
                current = parent
                continue
            case ast.BoolOp(op=ast.And()) | ast.UnaryOp(op=ast.Not()):
                return True
            case ast.If(test=test) | ast.While(test=test) | ast.Assert(test=test) | ast.IfExp(test=test):
                return test is current
            case ast.comprehension(ifs=ifs):
                return current in ifs
            case ast.Call(func=ast.Name(id="bool"), args=[arg], keywords=[]) if (
                arg is current and context.imports.builtin_is_unshadowed("bool")
            ):
                return True
            case _:
                return False
    return False


def _is_falsy_identity(rhs: ast.expr, scalar_kind: str, context: PythonFileContext) -> bool:
    match rhs:
        case ast.Constant(value=value):
            if scalar_kind == "bool":
                return value is False
            if scalar_kind == "int":
                return type(value) is int and value == 0
            if scalar_kind in {"float", "Decimal"}:
                return type(value) in {int, float} and value == 0
            return False
        case ast.Call(func=func, args=[arg], keywords=[]) if (
            scalar_kind == "Decimal"
            and context.module_imports.resolves(func, sources=_DECIMAL_SOURCES, symbol="Decimal")
            and isinstance(arg, ast.Constant)
            and arg.value in {0, "0", "0.0"}
        ):
            return True
        case _:
            return False


def _is_bool_return_disjunction(node: ast.BoolOp, context: PythonFileContext) -> bool:
    parent = context.parents.get(node)
    if not isinstance(parent, ast.Return) or parent.value is not node:
        return False
    enclosing = _owning_function(node, context)
    if enclosing is None or enclosing.returns is None:
        return False
    if not (isinstance(enclosing.returns, ast.Name) and enclosing.returns.id == "bool"):
        return False
    return any(isinstance(value, ast.Compare | ast.BoolOp | ast.UnaryOp) for value in node.values[1:])
