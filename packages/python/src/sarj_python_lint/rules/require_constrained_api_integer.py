from __future__ import annotations

import ast
from collections.abc import Collection, Mapping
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
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, module_rebindings
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_NO_BOUNDS = (
    "Declare the valid numeric domain for this integer request parameter with a constrained type or Query/Path bounds."
)
_NO_MAXIMUM = "This page size has no maximum, so one request can read every row. Add an upper bound, such as `Query(ge=1, le=100)`."
_PAGE_SIZE_NAMES = frozenset({"limit", "page_size", "per_page", "page_limit"})


@final
class RequireConstrainedApiInteger(Rule):
    id = "require-constrained-api-integer"
    code = "SARJ553"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare numeric bounds for scalar integer FastAPI request parameters.",
        rationale="A bare integer request parameter accepts negative and arbitrarily large values even when the service expects a bounded page size or ordinal. A page size with only a minimum still lets one request read every row.",
        remediation="Use PositiveInt, NonNegativeInt or a domain Annotated type, or declare the appropriate Query/Path bounds. Give a page size a maximum too, such as Query(ge=1, le=100). Keep signed and sentinel contracts explicit with a reasoned local exception.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks scalar builtin int annotations, optional unions and Annotated forms on source-proven FastAPI routes. Explicit bound metadata is accepted without guessing the intended minimum from a parameter name.",
            "Dependency/body/header/cookie injections, noninteger types, aliases, tests and generated sources are excluded. Query/Path defaults and Annotated metadata are recognized; cross-module aliases and custom validators are not interpreted.",
            "A GET parameter named limit, page_size, per_page or page_limit that has a minimum but no maximum receives a warning. It is not reported when the handler compares it, passes it to min, or hands it to a function of the same module, which may cap it.",
            "No automatic PositiveInt substitution is offered because zero, negative sentinels and signed domains need deliberate decisions.",
        ),
        examples={
            "unbounded-history-limit": RuleExample(
                title="The history API accepts any signed integer",
                outcome=ExampleOutcome.MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/versions')\ndef versions(limit: int = 25):\n    return limit\n"
                },
                focus_path="api.py",
                expected_count=1,
                public=True,
            ),
            "positive-history-limit": RuleExample(
                title="Declare the valid numeric domain",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "api.py": "from typing import Annotated\nfrom fastapi import APIRouter, Query\nrouter = APIRouter()\n@router.get('/versions')\ndef versions(limit: Annotated[int, Query(ge=1, le=100)] = 25):\n    return limit\n"
                },
                focus_path="api.py",
                expected_count=0,
                public=True,
            ),
            "history-limit-without-maximum": RuleExample(
                title="The history API has no largest page",
                outcome=ExampleOutcome.MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\nfrom pydantic import PositiveInt\nrouter = APIRouter()\n@router.get('/versions')\ndef versions(limit: PositiveInt = 25):\n    return limit\n"
                },
                focus_path="api.py",
                expected_count=1,
                public=True,
                scenario="page-size-maximum",
            ),
            "history-limit-with-maximum": RuleExample(
                title="One request reads at most 100 versions",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "api.py": "from typing import Annotated\nfrom fastapi import APIRouter, Query\nfrom pydantic import PositiveInt\nrouter = APIRouter()\n@router.get('/versions')\ndef versions(limit: Annotated[PositiveInt, Query(le=100)] = 25):\n    return limit\n"
                },
                focus_path="api.py",
                expected_count=0,
                public=True,
                scenario="page-size-maximum",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        aliases = _module_aliases(context.tree)
        findings: list[Diagnostic] = []
        for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            routes = context.fastapi.routes(node)
            if not routes:
                continue
            reads_page = any(route.method == "get" for route in routes)
            args = (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
            defaults = _argument_defaults(node)
            for arg in args:
                default = defaults.get(arg.arg)
                if _unbounded_request_argument(arg, default, context, aliases):
                    message, severity = _NO_BOUNDS, Severity.ERROR
                elif (
                    reads_page
                    and arg.arg in _PAGE_SIZE_NAMES
                    and _lacks_maximum(arg, default, context, aliases)
                    and not _may_be_capped(node, arg.arg, context)
                ):
                    message, severity = _NO_MAXIMUM, Severity.WARNING
                else:
                    continue
                if context.suppressions.is_suppressed(arg.lineno, self.code):
                    continue
                findings.append(
                    Diagnostic(
                        context.path,
                        arg.lineno,
                        arg.col_offset + 1,
                        self.code,
                        message,
                        severity=severity,
                    )
                )
        return findings


def _argument_defaults(function: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, ast.expr]:
    positional = (*function.args.posonlyargs, *function.args.args)
    defaults = {
        argument.arg: value
        for argument, value in zip(
            positional[len(positional) - len(function.args.defaults) :], function.args.defaults, strict=True
        )
    }
    defaults.update(
        {
            argument.arg: value
            for argument, value in zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True)
            if value is not None
        }
    )
    return defaults


_TYPING_SOURCES = frozenset({"typing", "typing_extensions"})
_BUILTIN_SOURCES = frozenset({"builtins"})
_PYDANTIC_TYPE_SOURCES = frozenset({"pydantic", "pydantic.types"})
_UNBOUNDED_INTEGERS = frozenset({"StrictInt"})
_PAGE_SIZE_INTEGERS = frozenset({"StrictInt", "PositiveInt", "NonNegativeInt"})
_PYDANTIC_VALIDATOR_SOURCES = frozenset({"pydantic", "pydantic.functional_validators"})
_PYDANTIC_VALIDATORS = ("AfterValidator", "BeforeValidator", "PlainValidator", "WrapValidator")


def _module_aliases(tree: ast.Module) -> dict[str, ast.expr]:
    candidates: dict[str, ast.expr] = {}
    ambiguous: set[str] = set()
    for statement in tree.body:
        match statement:
            case ast.TypeAlias(name=ast.Name(id=name), value=value, type_params=[]):
                pass
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                pass
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value):
                pass
            case _:
                continue
        if name in candidates:
            ambiguous.add(name)
        else:
            candidates[name] = value
    if not candidates:
        return {}
    rebound = module_rebindings(tree)
    return {name: expr for name, expr in candidates.items() if name not in ambiguous and name not in rebound}


def _unbounded_request_argument(
    argument: ast.arg, default: ast.expr | None, context: PythonFileContext, aliases: Mapping[str, ast.expr]
) -> bool:
    if argument.annotation is None:
        return False
    chain = _expanded_annotations(argument.annotation, aliases)
    if not _bare_integer(argument.annotation, context, aliases):
        return False
    expressions = [*chain, *((default,) if default is not None else ())]
    return not any(_constraint_or_injection(part, context) for part in expressions)


def _lacks_maximum(
    argument: ast.arg, default: ast.expr | None, context: PythonFileContext, aliases: Mapping[str, ast.expr]
) -> bool:
    if argument.annotation is None or not _bare_integer(
        argument.annotation, context, aliases, symbols=_PAGE_SIZE_INTEGERS
    ):
        return False
    annotations = _expanded_annotations(argument.annotation, aliases)
    if any(_has_unread_metadata(part, context, aliases) for part in annotations):
        return False
    return not any(
        _caps_or_injects(call, context)
        for expression in (*annotations, *((default,) if default is not None else ()))
        for call in walk_ast(expression)
        if isinstance(call, ast.Call)
    )


def _has_unread_metadata(annotation: ast.expr, context: PythonFileContext, aliases: Mapping[str, ast.expr]) -> bool:
    match annotation:
        case ast.Subscript(value=value, slice=ast.Tuple(elts=[_, *metadata])) if context.module_imports.resolves(
            value, sources=_TYPING_SOURCES, symbol="Annotated"
        ):
            return any(
                not isinstance(item, ast.Call | ast.Constant)
                and not (isinstance(item, ast.Name) and isinstance(aliases.get(item.id), ast.Call | ast.Constant))
                for item in metadata
            )
        case _:
            return False


def _caps_or_injects(call: ast.Call, context: PythonFileContext) -> bool:
    imports = context.module_imports
    if imports.resolved_symbol(call.func, sources=_ANNOTATED_BOUND_SOURCES) in {"Ge", "Gt"}:
        return False
    if imports.resolved_symbol(call.func, sources=_BOUNDED_PARAM_SOURCES) not in _BOUNDED_PARAM_SYMBOLS:
        return True
    return any(
        keyword.arg is None
        or (
            keyword.arg in {"le", "lt"}
            and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is None)
        )
        for keyword in call.keywords
    )


def _may_be_capped(function: ast.FunctionDef | ast.AsyncFunctionDef, name: str, context: PythonFileContext) -> bool:
    local = {node.name for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)} | {"min"}
    return any(
        isinstance(part, ast.Name) and part.id == name
        for statement in function.body
        for node in walk_ast(statement)
        for operand in _capping_operands(node, local)
        for part in walk_ast(operand)
    )


def _capping_operands(node: ast.AST, local: Collection[str]) -> tuple[ast.expr, ...]:
    match node:
        case ast.Compare(left=left, comparators=comparators):
            return (left, *comparators)
        case ast.Call(func=ast.Name(id=called) | ast.Attribute(value=ast.Name(id="self"), attr=called)):
            return (*node.args, *(keyword.value for keyword in node.keywords)) if called in local else ()
        case _:
            return ()


_INJECTION_SOURCES = frozenset({"fastapi", "fastapi.params"})
_INJECTION_SYMBOLS = frozenset({"Depends", "Security", "Body", "Header", "Cookie", "Form", "File"})
_ANNOTATED_BOUND_SOURCES = frozenset({"annotated_types"})
_ANNOTATED_BOUND_SYMBOLS = frozenset({"Ge", "Gt", "Le", "Lt"})
_BOUNDED_PARAM_SOURCES = frozenset({"fastapi", "fastapi.params", "pydantic", "pydantic.fields", "annotated_types"})
_BOUNDED_PARAM_SYMBOLS = frozenset({"Query", "Path", "Field", "Interval"})


def _expanded_annotations(
    annotation: ast.expr, aliases: Mapping[str, ast.expr], *, seen: frozenset[str] = frozenset()
) -> list[ast.expr]:
    parsed = AnnotationSemantics.parse(annotation) or annotation
    collected = [parsed]
    match parsed:
        case ast.Name(id=name) if name in aliases and name not in seen:
            collected.extend(_expanded_annotations(aliases[name], aliases, seen=seen | {name}))
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            collected.extend(_expanded_annotations(left, aliases, seen=seen))
            collected.extend(_expanded_annotations(right, aliases, seen=seen))
        case ast.Subscript(slice=ast.Tuple(elts=elements)):
            for element in elements:
                collected.extend(_expanded_annotations(element, aliases, seen=seen))
        case ast.Subscript(slice=inner):
            collected.extend(_expanded_annotations(inner, aliases, seen=seen))
        case _:
            pass
    return collected


def _bare_integer(
    annotation: ast.expr | None,
    context: PythonFileContext,
    aliases: Mapping[str, ast.expr],
    *,
    seen: frozenset[str] = frozenset(),
    symbols: frozenset[str] = _UNBOUNDED_INTEGERS,
) -> bool:
    if annotation is None:
        return False
    match AnnotationSemantics.parse(annotation) or annotation:
        case ast.Name(id="int"):
            return context.module_imports.builtin_is_unshadowed("int")
        case (ast.Name() | ast.Attribute()) as target if (
            context.module_imports.resolves(target, sources=_BUILTIN_SOURCES, symbol="int")
            or context.module_imports.resolved_symbol(target, sources=_PYDANTIC_TYPE_SOURCES) in symbols
        ):
            return True
        case ast.Name(id=name) if name in aliases and name not in seen:
            return _bare_integer(aliases[name], context, aliases, seen=seen | {name}, symbols=symbols)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _is_nullable_bare_integer((left, right), context, aliases, seen=seen, symbols=symbols)
        case ast.Subscript(value=value, slice=inner) if context.module_imports.resolves(
            value, sources=_TYPING_SOURCES, symbol="Optional"
        ):
            return _bare_integer(inner, context, aliases, seen=seen, symbols=symbols)
        case ast.Subscript(value=value, slice=ast.Tuple(elts=elements)) if context.module_imports.resolves(
            value, sources=_TYPING_SOURCES, symbol="Union"
        ):
            return _is_nullable_bare_integer(elements, context, aliases, seen=seen, symbols=symbols)
        case ast.Subscript(value=value, slice=ast.Tuple(elts=elements)) if context.module_imports.resolves(
            value, sources=_TYPING_SOURCES, symbol="Annotated"
        ):
            return bool(elements) and _bare_integer(elements[0], context, aliases, seen=seen, symbols=symbols)
        case _:
            return False


def _is_nullable_bare_integer(
    members: tuple[ast.expr, ...] | list[ast.expr],
    context: PythonFileContext,
    aliases: Mapping[str, ast.expr],
    *,
    seen: frozenset[str],
    symbols: frozenset[str],
) -> bool:
    non_null = [member for member in members if not _none_annotation(AnnotationSemantics.parse(member) or member)]
    return len(non_null) == 1 and _bare_integer(non_null[0], context, aliases, seen=seen, symbols=symbols)


def _none_annotation(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _constraint_or_injection(node: ast.expr, context: PythonFileContext) -> bool:
    return any(_is_constraint_or_injection_call(item, context) for item in walk_ast(node) if isinstance(item, ast.Call))


def _is_constraint_or_injection_call(item: ast.Call, context: PythonFileContext) -> bool:
    imports = context.module_imports
    if (
        imports.resolved_symbol(item.func, sources=_INJECTION_SOURCES) in _INJECTION_SYMBOLS
        or imports.resolved_symbol(item.func, sources=_PYDANTIC_VALIDATOR_SOURCES) in _PYDANTIC_VALIDATORS
        or imports.resolved_symbol(item.func, sources=_ANNOTATED_BOUND_SOURCES) in _ANNOTATED_BOUND_SYMBOLS
    ):
        return True
    return imports.resolved_symbol(item.func, sources=_BOUNDED_PARAM_SOURCES) in _BOUNDED_PARAM_SYMBOLS and any(
        keyword.arg in {"ge", "gt", "le", "lt"}
        and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is None)
        for keyword in item.keywords
    )
