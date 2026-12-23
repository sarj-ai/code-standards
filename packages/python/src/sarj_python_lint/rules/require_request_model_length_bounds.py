from __future__ import annotations

import ast
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, Literal, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name as _tail
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._enum_declarations import stdlib_enum_base
from sarj_python_lint.rules._model_scope import parse_annotation
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext


type _SizedKind = Literal["string", "list", "set", "tuple"]

_PYDANTIC: Final = frozenset({"pydantic", "pydantic.main"})
_FASTAPI: Final = frozenset({"fastapi", "fastapi.params", "fastapi.param_functions"})
_SIZED: Final[Mapping[str, _SizedKind]] = {
    "str": "string",
    "list": "list",
    "set": "set",
    "frozenset": "set",
    "List": "list",
    "Set": "set",
    "FrozenSet": "set",
    "Sequence": "list",
}
_CONSTRAINED: Final[Mapping[str, _SizedKind]] = {
    "constr": "string",
    "conlist": "list",
    "conset": "set",
    "confrozenset": "set",
}
_PATTERN: Final = frozenset({"pattern", "regex"})
_ESCAPE: Final = re.compile(r"\\.")
_UNBOUNDED: Final = re.compile(r"[*+]|\{\d*,\}")
_MAX: Final = frozenset({"max_length", "max_items"})
_WRAPPERS: Final = frozenset(
    {"Optional", "Annotated", "Union", "list", "List", "Sequence", "set", "Set", "tuple", "Tuple"}
)
_MESSAGE = (
    "Request field `{field}` is a {kind} without max_length, so a value of any size passes validation; declare "
    "max_length with `Field`, `StringConstraints` or `annotated_types.Len`."
)
_BAD = (
    "from fastapi import APIRouter\n"
    "from pydantic import BaseModel\n"
    "router = APIRouter()\n"
    "class RenameReport(BaseModel):\n"
    "    name: str\n"
    "@router.post('/reports/{report_id}/name')\n"
    "def rename(report_id: str, body: RenameReport) -> None: ...\n"
)
_GOOD = (
    "from fastapi import APIRouter\n"
    "from pydantic import BaseModel, Field\n"
    "router = APIRouter()\n"
    "class RenameReport(BaseModel):\n"
    "    name: str = Field(max_length=200)\n"
    "@router.post('/reports/{report_id}/name')\n"
    "def rename(report_id: str, body: RenameReport) -> None: ...\n"
)


@final
class RequireRequestModelLengthBounds(ProjectRule):
    id = "require-request-model-length-bounds"
    code = "SARJ642"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="String and list fields of FastAPI request models declare max_length.",
        rationale=(
            "A request model field typed `str` or `list[...]` without an upper bound accepts a value of any size, "
            "which handlers then store, render or forward to costly downstream work. Declaring `max_length` on the "
            "model rejects oversized input at the boundary with a uniform 422."
        ),
        remediation=(
            "Set `max_length` with `Field(...)`, `Annotated[str, StringConstraints(...)]` or "
            "`annotated_types.Len(...)`."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "A request model is a Pydantic model defined in the same file as a source-proven FastAPI route that "
                "takes it as a parameter (also inside Optional, Annotated, unions or lists), plus same-file models "
                "nested in its fields. Models imported from other modules are not inspected."
            ),
            (
                "Checks fields annotated `str`, `list`, `set`, `frozenset`, `Sequence`, variadic `tuple[T, ...]` or `constr`/`conlist`/"
                "`conset`, optionally inside Optional or Annotated; fixed-length tuples, underscore-prefixed and ClassVar attributes are "
                "skipped, as are collections of a `Literal` or of an `enum` class the project index resolves. Upper "
                "bounds are read from outer `Field`, `StringConstraints`, `constr`/`conlist`, `annotated_types.Len`/"
                "`MaxLen` (not element-level metadata inside a collection) and `model_config` `str_max_length` (call, dict literal, annotated, class keywords, or "
                "inherited from a same-file base); a literal `pattern` anchored with `^` and `$` and without `*`, `+` "
                "or open `{n,}` repetition is taken as a bound. Type aliases are not expanded, so a field typed with "
                "a bounded alias is not reported. A missing `min_length` is not reported."
            ),
            (
                "Route authentication and service-wide request body limits are not considered: an unbounded field on "
                "an authenticated or internal route is still reported."
            ),
            "Parameters injected with Depends, Security, Header or Cookie, tests and generated files are excluded.",
        ),
        examples={
            "unbounded-request-string": RuleExample(
                title="A request string accepts empty and oversized values",
                outcome=ExampleOutcome.MATCH,
                files={"app/reports.py": _BAD},
                focus_path="app/reports.py",
                expected_count=1,
                public=True,
            ),
            "bounded-request-string": RuleExample(
                title="The request string declares both bounds",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/reports.py": _GOOD},
                focus_path="app/reports.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "BaseModel" not in context.symbol_source
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
        ):
            return []
        models = _models(context)
        if not models:
            return []
        requested = _request_models(context, models)
        contracts = DeclaredContracts(context)
        findings: list[Diagnostic] = []
        for model in sorted(requested, key=lambda node: node.lineno):
            bounded = _config_string_bounded(model, models)
            for statement in model.body:
                message = _field_message(statement, contracts, string_bounded=bounded)
                if message is None or context.suppressions.is_suppressed(statement.lineno, self.code):
                    continue
                findings.append(
                    Diagnostic(
                        context.path,
                        statement.lineno,
                        statement.col_offset + 1,
                        self.code,
                        message,
                        severity=Severity.ERROR,
                    )
                )
        return findings


def _models(context: PythonFileContext) -> dict[str, ast.ClassDef]:
    tree = context.tree
    if tree is None:
        return {}
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    models: dict[str, ast.ClassDef] = {}
    changed = True
    while changed:
        changed = False
        for node in classes:
            if node.name in models:
                continue
            if any(
                context.module_imports.resolves(_base_type(base), sources=_PYDANTIC, symbol="BaseModel")
                or ((base_id := _base_name(base)) is not None and base_id in models)
                for base in node.bases
            ):
                models[node.name] = node
                changed = True
    return models


def _base_type(base: ast.expr) -> ast.expr:
    return base.value if isinstance(base, ast.Subscript) else base


def _base_name(base: ast.expr) -> str | None:
    target = _base_type(base)
    return target.id if isinstance(target, ast.Name) else None


def _request_models(context: PythonFileContext, models: Mapping[str, ast.ClassDef]) -> list[ast.ClassDef]:
    pending = [
        name
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        if context.fastapi.routes(function)
        for name in _parameter_types(context, function)
        if name in models
    ]
    seen: dict[str, ast.ClassDef] = {}
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen[name] = models[name]
        pending.extend(item for item in _referenced_models(models[name]) if item in models)
    return list(seen.values())


def _parameter_types(context: PythonFileContext, function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[str]:
    for argument, default in _parameters(function):
        if argument.annotation is not None and not _is_injected(context, argument.annotation, default):
            yield from _named_types(argument.annotation)


def _parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[tuple[ast.arg, ast.expr | None]]:
    positional = (*function.args.posonlyargs, *function.args.args)
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(function.args.defaults))
    defaults.extend(function.args.defaults)
    return [
        *zip(positional, defaults, strict=True),
        *zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True),
    ]


def _referenced_models(model: ast.ClassDef) -> Iterator[str]:
    for base in model.bases:
        if (name := _base_name(base)) is not None:
            yield name
    for statement in model.body:
        match statement:
            case ast.AnnAssign(annotation=annotation):
                yield from _named_types(annotation)
            case _:
                pass


def _is_injected(context: PythonFileContext, annotation: ast.expr, default: ast.expr | None) -> bool:
    parsed = parse_annotation(annotation)
    nodes = [node for node in (parsed, default) if node is not None]
    return any(
        isinstance(item, ast.Call)
        and any(
            context.module_imports.resolves(item.func, sources=_FASTAPI, symbol=name)
            for name in ("Depends", "Security", "Header", "Cookie")
        )
        for node in nodes
        for item in walk_ast(node)
    )


def _named_types(annotation: ast.expr) -> Iterator[str]:
    match annotation:
        case ast.Name(id=name):
            yield name
        case ast.Constant(value=str() as text):
            try:
                yield from _named_types(ast.parse(text.strip(), mode="eval").body)
            except SyntaxError:
                return
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            yield from _named_types(left)
            yield from _named_types(right)
        case ast.Subscript(value=value, slice=inner) if _tail(value) in _WRAPPERS:
            members = inner.elts if isinstance(inner, ast.Tuple) else [inner]
            if _tail(value) == "Annotated":
                members = members[:1]
            for member in members:
                yield from _named_types(member)
        case _:
            return


def _field_message(statement: ast.stmt, contracts: DeclaredContracts, *, string_bounded: bool) -> str | None:
    if (
        not isinstance(statement, ast.AnnAssign)
        or not isinstance(statement.target, ast.Name)
        or statement.target.id.startswith("_")
        or _tail(_unwrap_classvar(statement.annotation)) == "ClassVar"
    ):
        return None
    match _sized(statement.annotation):
        case _Sized(kind="string") if string_bounded:
            return None
        case _Sized(element=element) if _closed(element, contracts) or _has_max(statement.annotation, statement.value):
            return None
        case _Sized(kind=kind):
            return _MESSAGE.format(field=statement.target.id, kind=kind)
        case None:
            return None


def _unwrap_classvar(annotation: ast.expr) -> ast.expr:
    parsed = parse_annotation(annotation) or annotation
    return parsed.value if isinstance(parsed, ast.Subscript) else parsed


@dataclass(frozen=True, slots=True)
class _Sized:
    kind: _SizedKind
    element: ast.expr | None


def _unwrap_optional(annotation: ast.expr) -> ast.expr | None:
    match annotation:
        case ast.Constant(value=str() as text):
            try:
                parsed = ast.parse(text.strip(), mode="eval").body
            except SyntaxError:
                return None
            return _unwrap_optional(parsed)
        case ast.BinOp(op=ast.BitOr()):
            member = _single_non_none_member(annotation)
            return None if member is None else _unwrap_optional(member)
        case ast.Subscript(value=value, slice=inner) if _tail(value) == "Optional":
            return _unwrap_optional(inner)
        case ast.Subscript(value=value, slice=ast.Tuple(elts=elts)) if _tail(value) == "Union":
            members = [member for member in elts if not _is_none(member)]
            return _unwrap_optional(members[0]) if len(members) == 1 else annotation
        case _:
            return annotation


def _single_non_none_member(node: ast.expr) -> ast.expr | None:
    members = [member for member in _union_members(node) if not _is_none(member)]
    return members[0] if len(members) == 1 else None


def _sized(annotation: ast.expr) -> _Sized | None:
    match _unwrap_optional(annotation):
        case ast.Subscript(value=value, slice=ast.Tuple(elts=[first, *_])) if _tail(value) == "Annotated":
            return _sized(first)
        case ast.Subscript(
            value=value,
            slice=ast.Tuple(elts=[element, ast.Constant(value=ellipsis)]),
        ) if ellipsis is Ellipsis and _tail(value) in {"tuple", "Tuple"}:
            return _Sized("tuple", element)
        case ast.Subscript(value=value, slice=inner) if _tail(value) != "str":
            return _kind(_SIZED.get(_tail(value) or ""), inner)
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return _kind(_SIZED.get(name), None)
        case ast.Call(func=function, args=arguments):
            return _kind(_CONSTRAINED.get(_tail(function) or ""), arguments[0] if arguments else None)
        case _:
            return None


def _kind(kind: _SizedKind | None, element: ast.expr | None) -> _Sized | None:
    return None if kind is None else _Sized(kind, element)


def _closed(element: ast.expr | None, contracts: DeclaredContracts) -> bool:
    if element is None:
        return False
    match _unwrap_optional(element):
        case ast.Subscript(value=value, slice=ast.Tuple(elts=[first, *_])) if _tail(value) == "Annotated":
            return _closed(first, contracts)
        case ast.Subscript(value=value) if _tail(value) == "Literal":
            return True
        case ast.Name() | ast.Attribute() as target:
            declared = contracts.class_type(target)
            return declared is not None and any(
                stdlib_enum_base(base, contracts.imports_for(declared.unit)) is not None
                for base in declared.declaration.bases
            )
        case _:
            return False


def _union_members(node: ast.expr) -> Iterator[ast.expr]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        yield from _union_members(node.left)
        yield from _union_members(node.right)
    else:
        yield node


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _has_max(annotation: ast.expr, default: ast.expr | None) -> bool:
    return _annotation_has_max(annotation) or (
        default is not None and any(_call_has_max(node) for node in walk_ast(default))
    )


def _annotation_has_max(annotation: ast.expr) -> bool:
    match _unwrap_optional(annotation):
        case ast.Subscript(value=value, slice=ast.Tuple(elts=[first, *metadata])) if _tail(value) == "Annotated":
            return any(_call_has_max(node) for item in metadata for node in walk_ast(item)) or _annotation_has_max(
                first
            )
        case ast.Call(func=function) as call if (_tail(function) or "") in _CONSTRAINED:
            return _call_has_max(call)
        case _:
            return False


def _call_has_max(node: ast.AST) -> bool:
    match node:
        case ast.Call(keywords=keywords) if any(_keyword_has_max(keyword) for keyword in keywords):
            return True
        case ast.Call(func=function, args=[_, _, *_]) if _tail(function) == "Len":
            return True
        case ast.Call(func=function, args=[_, *_]) if _tail(function) == "MaxLen":
            return True
        case _:
            return False


def _keyword_has_max(keyword: ast.keyword) -> bool:
    return keyword.arg in _MAX or (keyword.arg in _PATTERN and _bounded_pattern(keyword.value))


def _bounded_pattern(value: ast.expr) -> bool:
    if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
        return False
    body = _ESCAPE.sub("", value.value)
    return body.startswith("^") and body.endswith("$") and _UNBOUNDED.search(body) is None


def _config_string_bounded(model: ast.ClassDef, models: Mapping[str, ast.ClassDef]) -> bool:
    pending = [model]
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current.name in seen:
            continue
        seen.add(current.name)
        if "str_max_length" in {keyword.arg for keyword in current.keywords} | _config_keys(current):
            return True
        pending.extend(
            models[name] for base in current.bases if (name := _base_name(base)) is not None and name in models
        )
    return False


def _config_keys(model: ast.ClassDef) -> set[str | None]:
    for statement in model.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id="model_config")], value=value)
                | ast.AnnAssign(target=ast.Name(id="model_config"), value=ast.expr() as value)
            ):
                return _mapping_keys(value)
            case _:
                pass
    return set()


def _mapping_keys(value: ast.expr) -> set[str | None]:
    match value:
        case ast.Call(keywords=keywords):
            return {keyword.arg for keyword in keywords}
        case ast.Dict(keys=keys):
            return {key.value for key in keys if isinstance(key, ast.Constant) and isinstance(key.value, str)}
        case _:
            return set()
