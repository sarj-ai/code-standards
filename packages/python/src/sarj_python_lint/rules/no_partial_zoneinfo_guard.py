import ast
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._imports import ImportIndex


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


class _ZoneFailure(StrEnum):
    MISSING = "ZoneInfoNotFoundError"
    MALFORMED = "ValueError"
    UNREADABLE = "OSError"


_ZONEINFO = frozenset({"zoneinfo"})
_EVERY_FAILURE = frozenset(_ZoneFailure)
_BUILTIN_COVERAGE: Final = MappingProxyType(
    {
        "KeyError": frozenset({_ZoneFailure.MISSING}),
        "LookupError": frozenset({_ZoneFailure.MISSING}),
        "ValueError": frozenset({_ZoneFailure.MALFORMED}),
        "OSError": frozenset({_ZoneFailure.UNREADABLE}),
        "IOError": frozenset({_ZoneFailure.UNREADABLE}),
        "EnvironmentError": frozenset({_ZoneFailure.UNREADABLE}),
        "Exception": _EVERY_FAILURE,
        "BaseException": _EVERY_FAILURE,
    }
)
_REJECT = """from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def resolve_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")
"""
_ACCEPT = """from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def resolve_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError, OSError:
        return ZoneInfo("UTC")
"""
_FIXED = """from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def resolve_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return ZoneInfo("UTC")
"""
_RAISING_VALIDATOR = """from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def validate_zone(value: str) -> str:
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError:
        msg = f"Invalid timezone: {value}"
        raise ValueError(msg) from None
    return value
"""
_RAISING_VALIDATOR_FIXED = """from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def validate_zone(value: str) -> str:
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError, OSError:
        msg = f"Invalid timezone: {value}"
        raise ValueError(msg) from None
    return value
"""


@final
class NoPartialZoneinfoGuard(Rule):
    id = "no-partial-zoneinfo-guard"
    code = "SARJ745"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="A try around ZoneInfo(name) catches only some of the ways a zone name fails to load.",
        rationale=(
            "`ZoneInfo(name)` raises `ZoneInfoNotFoundError` for an unknown key, `ValueError` for a malformed one "
            "(absolute or `..` paths, empty strings) and `OSError` when the key is too long for the file system to "
            "open from the `tzdata` package. A guard that names only some of them lets the others escape, so a "
            "request with a 300-character zone becomes a server error instead of a validation error, and a "
            "fallback to a default zone crashes instead of falling back."
        ),
        remediation=(
            "Catch `ZoneInfoNotFoundError, ValueError, OSError` together, or type the value as `zoneinfo.ZoneInfo` "
            "so Pydantic validates it and reports every failure as a validation error."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Only a `try` whose body calls `zoneinfo.ZoneInfo` with a non-literal argument and that has a handler for `ZoneInfoNotFoundError`, `KeyError` or `LookupError` is checked.",
            "A missing `ValueError` is accepted when every handler raises, because the `ValueError` then escapes like the handler's own error.",
            "The fix adds the missing errors only when the lookup is the whole `try` body, its argument is a name or attribute, one handler without `as` covers it and no other `try` or `with` encloses it.",
        ),
        examples={
            "fallback-misses-malformed-and-long-names": RuleExample(
                title="A fallback to UTC catches only an unknown zone",
                outcome=ExampleOutcome.MATCH,
                files={"app/zones.py": _REJECT},
                fixed_files={"app/zones.py": _FIXED},
                focus_path="app/zones.py",
                expected_count=1,
                public=True,
            ),
            "fallback-catches-every-failure": RuleExample(
                title="A fallback to UTC catches every zone failure",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/zones.py": _ACCEPT},
                focus_path="app/zones.py",
                expected_count=0,
                public=True,
            ),
            "raising-validator-misses-os-error": RuleExample(
                title="A raising validator lets OSError escape",
                outcome=ExampleOutcome.MATCH,
                files={"app/settings.py": _RAISING_VALIDATOR},
                focus_path="app/settings.py",
                expected_count=1,
                public=False,
            ),
            "raising-validator-catches-os-error": RuleExample(
                title="A raising validator catches OSError and lets ValueError propagate",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/settings.py": _RAISING_VALIDATOR_FIXED},
                focus_path="app/settings.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or "ZoneInfo" not in context.source:
            return []
        imports = ImportIndex.from_tree(context.tree)
        findings: list[Diagnostic] = []
        for statement in context.nodes(ast.Try):
            call = _zone_lookup(statement.body, imports, context.parents)
            if call is None or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            missing = _uncaught(statement, imports)
            if missing:
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=call.lineno,
                        col=call.col_offset + 1,
                        code=self.code,
                        severity=Severity.ERROR,
                        message=(
                            f"`{ast.unparse(call)}` can also raise {' and '.join(f'`{failure.value}`' for failure in missing)}, which this guard does not "
                            "catch; catch `ZoneInfoNotFoundError, ValueError, OSError`, or type the value as "
                            "`zoneinfo.ZoneInfo`."
                        ),
                        fixes=_guard_fix(statement, call, missing, context, imports),
                    )
                )
        return findings


def _uncaught(statement: ast.Try, imports: ImportIndex) -> list[_ZoneFailure]:
    caught: set[_ZoneFailure] = set()
    for handler in statement.handlers:
        caught.update(_covered(handler, imports))
    if _ZoneFailure.MISSING not in caught:
        return []
    needed = set(_EVERY_FAILURE)
    if all(_ends_in_raise(handler) for handler in statement.handlers):
        needed.discard(_ZoneFailure.MALFORMED)
    return [failure for failure in _ZoneFailure if failure in needed and failure not in caught]


def _guard_fix(
    statement: ast.Try,
    call: ast.Call,
    missing: Sequence[_ZoneFailure],
    context: PythonFileContext,
    imports: ImportIndex,
) -> tuple[Fix, ...]:
    if (
        not _only_looks_up(statement.body, call)
        or _inside_handler(statement, context.parents)
        or not all(imports.builtin_is_unshadowed(failure.value) for failure in missing)
    ):
        return ()
    match statement.handlers:
        case [ast.ExceptHandler(type=ast.expr() as caught, name=None)]:
            pass
        case _:
            return ()
    added = "".join(f", {failure.value}" for failure in missing)
    match caught:
        case ast.Tuple(elts=[*_, previous, last]) if "(" not in _between(previous, last, context.source):
            edits = (_insertion(last.end_lineno, last.end_col_offset, added),)
        case ast.Tuple():
            return ()
        case _:
            edits = (
                _insertion(caught.lineno, caught.col_offset, "("),
                _insertion(caught.end_lineno, caught.end_col_offset, f"{added})"),
            )
    return (
        Fix(
            title="Catch every way the zone lookup fails",
            safety=AutofixPolicy.SAFE,
            source_hash=python_source_hash(context.source),
            edits=edits,
        ),
    )


def _between(previous: ast.expr, following: ast.expr, source: str) -> str:
    lines = source.encode("utf-8").split(b"\n")[(previous.end_lineno or previous.lineno) - 1 : following.lineno]
    lines[-1] = lines[-1][: following.col_offset]
    lines[0] = lines[0][previous.end_col_offset :]
    return b"\n".join(lines).decode("utf-8")


def _insertion(line: int | None, column: int | None, text: str) -> TextEdit:
    if line is None or column is None:
        msg = "parsed expression has no end position"
        raise ValueError(msg)
    return TextEdit(line, column + 1, line, column + 1, text)


def _only_looks_up(body: Sequence[ast.stmt], call: ast.Call) -> bool:
    match body:
        case [
            ast.Expr(value=value)
            | ast.Return(value=value)
            | ast.Assign(targets=[ast.Name()], value=value)
            | ast.AnnAssign(target=ast.Name(), value=value)
        ] if value is call:
            return isinstance(call.args[0] if call.args else call.keywords[0].value, ast.Name | ast.Attribute)
        case _:
            return False


def _inside_handler(statement: ast.Try, parents: Mapping[ast.AST, ast.AST]) -> bool:
    node: ast.AST = statement
    while (parent := parents.get(node)) is not None and not isinstance(
        parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda
    ):
        if isinstance(parent, ast.Try | ast.TryStar | ast.With | ast.AsyncWith):
            return True
        node = parent
    return False


def _zone_lookup(body: Sequence[ast.stmt], imports: ImportIndex, parents: Mapping[ast.AST, ast.AST]) -> ast.Call | None:
    for statement in body:
        for node in walk_ast(statement):
            match node:
                case (
                    ast.Call(args=[argument], keywords=[])
                    | ast.Call(args=[], keywords=[ast.keyword(arg="key", value=argument)])
                ):
                    if (
                        not isinstance(argument, ast.Constant)
                        and imports.resolves(node.func, sources=_ZONEINFO, symbol="ZoneInfo")
                        and not _in_returned_lambda_body(node, statement, parents)
                    ):
                        return node
                case _:
                    continue
    return None


def _in_returned_lambda_body(node: ast.AST, root: ast.stmt, parents: Mapping[ast.AST, ast.AST]) -> bool:
    while node is not root:
        parent = parents[node]
        if isinstance(parent, ast.Lambda) and node is parent.body:
            owner = parents[parent]
            if isinstance(owner, ast.Return) and owner.value is parent:
                return True
        node = parent
    return False


def _covered(handler: ast.ExceptHandler, imports: ImportIndex) -> frozenset[_ZoneFailure]:
    match handler.type:
        case ast.Tuple(elts=elements):
            caught = elements
        case ast.expr() as single:
            caught = [single]
        case None:
            return _EVERY_FAILURE
    covered: set[_ZoneFailure] = set()
    for item in caught:
        if imports.resolves(item, sources=_ZONEINFO, symbol="ZoneInfoNotFoundError"):
            covered.add(_ZoneFailure.MISSING)
        elif isinstance(item, ast.Name) and imports.builtin_is_unshadowed(item.id):
            covered.update(_BUILTIN_COVERAGE.get(item.id, ()))
    return frozenset(covered)


def _ends_in_raise(handler: ast.ExceptHandler) -> bool:
    return bool(handler.body) and isinstance(handler.body[-1], ast.Raise)
