import ast
from enum import StrEnum
from types import MappingProxyType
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
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only a `try` whose body calls `zoneinfo.ZoneInfo` with a non-literal argument and that has a handler for `ZoneInfoNotFoundError`, `KeyError` or `LookupError` is checked.",
            "A missing `ValueError` is accepted when every handler raises, because the `ValueError` then escapes like the handler's own error.",
        ),
        examples={
            "fallback-misses-malformed-and-long-names": RuleExample(
                title="A fallback to UTC catches only an unknown zone",
                outcome=ExampleOutcome.MATCH,
                files={"app/zones.py": _REJECT},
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
                            f"`{ast.unparse(call)}` can also raise {' and '.join(missing)}, which this guard does not "
                            "catch; catch `ZoneInfoNotFoundError, ValueError, OSError`, or type the value as "
                            "`zoneinfo.ZoneInfo`."
                        ),
                    )
                )
        return findings


def _uncaught(statement: ast.Try, imports: ImportIndex) -> list[str]:
    caught: set[_ZoneFailure] = set()
    for handler in statement.handlers:
        caught.update(_covered(handler, imports))
    if _ZoneFailure.MISSING not in caught:
        return []
    needed = set(_EVERY_FAILURE)
    if all(_ends_in_raise(handler) for handler in statement.handlers):
        needed.discard(_ZoneFailure.MALFORMED)
    return [f"`{failure.value}`" for failure in _ZoneFailure if failure in needed and failure not in caught]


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
