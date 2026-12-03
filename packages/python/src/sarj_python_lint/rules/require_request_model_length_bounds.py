from __future__ import annotations

import ast
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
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


_PYDANTIC: Final = frozenset({"pydantic", "pydantic.main"})
_FASTAPI: Final = frozenset({"fastapi", "fastapi.params", "fastapi.param_functions"})
_SIZED: Final = {
    "str": "string",
    "list": "list",
    "set": "set",
    "frozenset": "set",
    "List": "list",
    "Set": "set",
    "FrozenSet": "set",
    "Sequence": "list",
}
_CONSTRAINED: Final = {"constr": "string", "conlist": "list", "conset": "set", "confrozenset": "set"}
_PATTERN: Final = frozenset({"pattern", "regex"})
_ESCAPE: Final = re.compile(r"\\.")
_UNBOUNDED: Final = re.compile(r"[*+]|\{\d*,\}")
_EMPTY_FACTORIES: Final = frozenset({"list", "set", "frozenset", "tuple", "str"})
_MIN: Final = frozenset({"min_length", "min_items"})
_MAX: Final = frozenset({"max_length", "max_items"})
_WRAPPERS: Final = frozenset({"Optional", "Annotated", "Union", "list", "List", "Sequence", "set", "Set", "tuple"})
_MESSAGE = (
    "Request field `{field}` is a {kind} without {missing}. Without both bounds an empty value and an arbitrarily "
    "large one pass validation; declare them with `Field`, `StringConstraints` or `annotated_types.Len`."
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
    "    name: str = Field(min_length=1, max_length=200)\n"
    "@router.post('/reports/{report_id}/name')\n"
    "def rename(report_id: str, body: RenameReport) -> None: ...\n"
)


@final
class RequireRequestModelLengthBounds(Rule):
    id = "require-request-model-length-bounds"
    code = "SARJ642"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="String and list fields of FastAPI request models declare min_length and max_length.",
        rationale=(
            "A request model field typed `str` or `list[...]` accepts `''`, whitespace-only text and `[]` as well as "
            "values of any size. Handlers then re-check emptiness by hand or store and process unbounded input. "
            "Declaring both bounds on the model rejects these at the boundary with a uniform 422."
        ),
        remediation=(
            "Set `min_length` and `max_length` with `Field(...)`, `Annotated[str, StringConstraints(...)]` or "
            "`annotated_types.Len(...)`. A field whose default is empty (`''`, `[]` or an empty factory) only needs "
            "`max_length`."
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
                "Checks fields annotated `str`, `list`, `set`, `frozenset`, `Sequence` or `constr`/`conlist`/"
                "`conset`, optionally inside Optional or Annotated; underscore-prefixed and ClassVar attributes are "
                "skipped. Bounds are read from `Field`, `StringConstraints`, `constr`/`conlist`, "
                "`annotated_types.Len`/`MinLen`/`MaxLen` and `model_config` string bounds (call, dict literal, "
                "annotated, class keywords, or inherited from a same-file base); a literal `pattern` anchored with `^` "
                "and `$` and without `*`, `+` or open `{n,}` repetition is taken as bounding both ends. Type aliases are not expanded, so a field typed with a bounded alias is not reported. An "
                "empty default declares that empty is valid, so only `max_length` is required for it."
            ),
            "Parameters injected with Depends, Security, Header or Cookie, tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="unbounded-request-string",
                title="A request string accepts empty and oversized values",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/reports.py", _BAD),),
                focus_path=PurePosixPath("app/reports.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="bounded-request-string",
                title="The request string declares both bounds",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/reports.py", _GOOD),),
                focus_path=PurePosixPath("app/reports.py"),
                expected_count=0,
                public=True,
            ),
        ),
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
        findings: list[Diagnostic] = []
        for model in sorted(requested, key=lambda node: node.lineno):
            bounded = _config_string_bounds(model, models)
            for statement in model.body:
                message = _field_message(statement, bounded)
                if message is None or context.suppressions.is_suppressed(statement.lineno, self.code):
                    continue
                findings.append(
                    Diagnostic(
                        context.path,
                        statement.lineno,
                        statement.col_offset + 1,
                        self.code,
                        message,
                        severity=Severity.WARNING,
                    )
                )
        return findings


def _models(context: PythonFileContext) -> dict[str, ast.ClassDef]:
    tree = context.tree
    if tree is None:
        return {}
    models: dict[str, ast.ClassDef] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and any(
            context.module_imports.resolves(base, sources=_PYDANTIC, symbol="BaseModel")
            or (isinstance(base, ast.Name) and base.id in models)
            for base in node.bases
        ):
            models[node.name] = node
    return models


def _request_models(context: PythonFileContext, models: dict[str, ast.ClassDef]) -> list[ast.ClassDef]:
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
        match base:
            case ast.Name(id=name):
                yield name
            case _:
                pass
    for statement in model.body:
        match statement:
            case ast.AnnAssign(annotation=annotation):
                yield from _named_types(annotation)
            case _:
                pass


def _is_injected(context: PythonFileContext, annotation: ast.expr, default: ast.expr | None) -> bool:
    nodes = [annotation] if default is None else [annotation, default]
    return any(
        isinstance(item, ast.Call)
        and any(
            context.module_imports.resolves(item.func, sources=_FASTAPI, symbol=name)
            for name in ("Depends", "Security", "Header", "Cookie")
        )
        for node in nodes
        for item in ast.walk(node)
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


def _tail(node: ast.expr) -> str | None:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case _:
            return None


def _field_message(statement: ast.stmt, string_bounds: frozenset[str]) -> str | None:
    if not isinstance(statement, ast.AnnAssign) or not isinstance(statement.target, ast.Name):
        return None
    if statement.target.id.startswith("_") or _tail(_unwrap_classvar(statement.annotation)) == "ClassVar":
        return None
    kind = _sized_kind(statement.annotation)
    if kind is None:
        return None
    declared = _declared_bounds(statement.annotation, statement.value)
    if kind == "string":
        declared |= string_bounds
    if _empty_default(statement.value):
        declared |= {"min_length"}
    missing = [label for label, names in (("min_length", _MIN), ("max_length", _MAX)) if not declared & names]
    if not missing:
        return None
    return _MESSAGE.format(field=statement.target.id, kind=kind, missing=" or ".join(missing))


def _unwrap_classvar(annotation: ast.expr) -> ast.expr:
    return annotation.value if isinstance(annotation, ast.Subscript) else annotation


def _empty_default(value: ast.expr | None) -> bool:
    match value:
        case ast.Constant(value=str() as text):
            return not text
        case ast.List(elts=[]) | ast.Tuple(elts=[]) | ast.Set(elts=[]):
            return True
        case ast.Call(func=function, args=[], keywords=[]) if _tail(function) in _EMPTY_FACTORIES:
            return True
        case ast.Call(func=function, args=arguments, keywords=keywords) if _tail(function) == "Field":
            defaults = [*arguments[:1], *(item.value for item in keywords if item.arg == "default")]
            factories = [item.value for item in keywords if item.arg == "default_factory"]
            return any(_empty_default(item) for item in defaults) or any(_empty_factory(item) for item in factories)
        case _:
            return False


def _empty_factory(value: ast.expr) -> bool:
    match value:
        case ast.Subscript(value=inner):
            return _empty_factory(inner)
        case ast.Lambda(body=body):
            return _empty_default(body)
        case _:
            return _tail(value) in _EMPTY_FACTORIES


def _sized_kind(annotation: ast.expr) -> str | None:
    match annotation:
        case ast.Constant(value=str() as text):
            try:
                return _sized_kind(ast.parse(text.strip(), mode="eval").body)
            except SyntaxError:
                return None
        case ast.BinOp(op=ast.BitOr()):
            members = [member for member in _union_members(annotation) if not _is_none(member)]
            return _sized_kind(members[0]) if len(members) == 1 else None
        case ast.Subscript(value=value, slice=inner) if _tail(value) == "Optional":
            return _sized_kind(inner)
        case ast.Subscript(value=value, slice=ast.Tuple(elts=[first, *_])) if _tail(value) == "Annotated":
            return _sized_kind(first)
        case ast.Subscript(value=value):
            name = _tail(value)
            return _SIZED.get(name) if name != "str" and name is not None else None
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return _SIZED.get(name)
        case ast.Call(func=function):
            return _CONSTRAINED.get(_tail(function) or "")
        case _:
            return None


def _union_members(node: ast.expr) -> Iterator[ast.expr]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        yield from _union_members(node.left)
        yield from _union_members(node.right)
    else:
        yield node


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _declared_bounds(annotation: ast.expr, default: ast.expr | None) -> frozenset[str]:
    declared: set[str] = set()
    for root in (annotation, default):
        if root is None:
            continue
        for call in ast.walk(root):
            if isinstance(call, ast.Call):
                declared.update(_call_bounds(call))
    return frozenset(declared)


def _call_bounds(call: ast.Call) -> set[str]:
    declared = {keyword.arg for keyword in call.keywords if keyword.arg in _MIN | _MAX}
    if any(keyword.arg in _PATTERN and _bounded_pattern(keyword.value) for keyword in call.keywords):
        declared.update({"min_length", "max_length"})
    match _tail(call.func), call.args:
        case "Len", [_, _, *_]:
            declared.update({"min_length", "max_length"})
        case "Len" | "MinLen", [_, *_]:
            declared.add("min_length")
        case "MaxLen", [_, *_]:
            declared.add("max_length")
        case _:
            pass
    return {bound for bound in declared if bound is not None}


def _bounded_pattern(value: ast.expr) -> bool:
    if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
        return False
    body = _ESCAPE.sub("", value.value)
    return body.startswith("^") and body.endswith("$") and _UNBOUNDED.search(body) is None


def _config_string_bounds(model: ast.ClassDef, models: dict[str, ast.ClassDef]) -> frozenset[str]:
    declared: set[str] = set()
    pending = [model]
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current.name in seen:
            continue
        seen.add(current.name)
        names = {keyword.arg for keyword in current.keywords} | _config_keys(current)
        declared.update(bound for key, bound in _CONFIG_BOUNDS.items() if key in names)
        pending.extend(models[base.id] for base in current.bases if isinstance(base, ast.Name) and base.id in models)
    return frozenset(declared)


_CONFIG_BOUNDS: Final = {"str_min_length": "min_length", "str_max_length": "max_length"}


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
