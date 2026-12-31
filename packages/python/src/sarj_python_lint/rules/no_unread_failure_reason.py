import ast
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import children, own_scope, walk as walk_ast
from sarj_python_lint.rules._ast_names import unqualified_name
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, DeclaredContracts
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._project_index import SourceUnit


_NAMED_TUPLES: Final = frozenset({"typing.NamedTuple", "typing_extensions.NamedTuple"})
_REASON: Final = re.compile(
    r"(?:failure_|refusal_)?reason|error(?:_(?:type|code|message|kind|reason))?|(?:failure|warning|refusal)_(?:type|code|message|kind)"
)
_DEFAULTS: Final = frozenset({"default", "default_factory", None})
_MAXIMUM_REEXPORTS: Final = 8

_PATH: Final = "tests/test_booking.py"
_TEST: Final = (
    "from dataclasses import dataclass\n\nfrom app.booking import book\n\n\n"
    "@dataclass(frozen=True)\nclass Refused:\n    reason: str\n\n\n"
    "def test_a_taken_seat_is_refused() -> None:\n"
    '    result = book("4A", taken={"4A"})\n\n'
)


class _TypeCheck(NamedTuple):
    assertion: ast.Assert
    checked: ast.expr


class _Reason(NamedTuple):
    record: str
    field: str


@final
class NoUnreadFailureReason(ProjectRule):
    id = "no-unread-failure-reason"
    code = "SARJ849"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="When a failure says why, check the reason in the test, not only the type.",
        rationale=(
            "Code that returns its failures often has one type for many of them and tells them apart in a field such as "
            "`reason` or `error`. A test that only asserts `isinstance(result, Refused)` passes for every other "
            "refusal too: a changed setup can start failing for an unrelated reason and the test stays green."
        ),
        remediation=(
            "Compare the whole value, `assert result == Refused(reason=...)`. When the text is not fixed, keep the "
            "`isinstance` and assert the part that is. In a parametrized test, give each case its own reason."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports `assert isinstance(x, T)` in a collected pytest test when `x` is a name, an attribute, a call or an "
                "awaited call that the test reads nowhere else. `T` must resolve to one top-level Pydantic model, "
                "dataclass or NamedTuple in the project that itself declares a required field called `reason`, "
                "`error` or a close variant, such as `error_type` or `failure_reason`. Tuples and unions of types, "
                "inherited fields, unittest assertions and Hypothesis tests are not reported."
            ),
            (
                "A field with a default, one that can be `None` and a `Literal` with a single value are ignored, since they "
                "need not say why. Any other read of `x` in the test silences the rule, even one that ignores the reason, and "
                "so does passing `x`, when it is a call, a name that the test already checked to be some `...Error` or "
                "`...Exception`: such tests convert an error they know. Reads through another name are not followed. A "
                "test that checks the reason elsewhere, for example in a log, is still reported."
            ),
        ),
        examples={
            "type-only": RuleExample(
                title="Any refusal passes",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _TEST + "    assert isinstance(result, Refused)\n"},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "whole-value": RuleExample(
                title="Only the expected refusal passes",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _TEST + '    assert result == Refused("the seat is taken")\n'},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or not is_test_path(context.path):
            return []
        contracts = DeclaredContracts(context)
        return [
            Diagnostic(
                context.path,
                assertion.lineno,
                assertion.col_offset + 1,
                self.code,
                f"`{reason.record}` says why in `{reason.field}`, but this test never reads it, so another failure passes too. "
                f"Compare the value: `assert ... == {reason.record}({reason.field}=...)`.",
                severity=Severity.WARNING,
            )
            for function in collected_tests(context.tree.body)
            if not _is_property_test(function)
            for assertion, checked in _type_only_checks(function, context)
            if (reason := _reason(checked, contracts)) is not None
        ]


def _is_property_test(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(decorator, ast.Call) and unqualified_name(decorator.func) == "given"
        for decorator in function.decorator_list
    )


def _type_only_checks(
    function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> Iterator[_TypeCheck]:
    if not context.imports.builtin_is_unshadowed("isinstance"):
        return
    for node in own_scope(function):
        match node:
            case ast.Assert(
                test=ast.Call(
                    func=ast.Name(id="isinstance"), args=[value, ast.Name() | ast.Attribute() as checked], keywords=[]
                )
            ) if not _is_read_again(value, function):
                yield _TypeCheck(node, checked)
            case _:
                pass


def _is_read_again(value: ast.expr, function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    if isinstance(value, ast.Await):
        value = value.value
    match value:
        case ast.Name(id=name):
            return any(
                isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load) and node is not value
                for node in walk_ast(function)
            )
        case ast.Attribute(value=ast.Name(id=owner)):
            return any(_reads_attribute_or_owner(node, value, owner) for node in walk_ast(function))
        case ast.Call():
            same = ast.dump(value)
            return _converts_a_checked_error(value, function) or any(
                isinstance(node, ast.Call) and node is not value and ast.dump(node) == same
                for node in walk_ast(function)
            )
        case _:
            return True


def _converts_a_checked_error(call: ast.Call, function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    arguments = (*call.args, *(keyword.value for keyword in call.keywords))
    converted = {argument.id for argument in arguments if isinstance(argument, ast.Name)}
    for node in walk_ast(function):
        match node:
            case ast.Assert(test=ast.Call(func=ast.Name(id="isinstance"), args=[ast.Name(id=name), error])) if (
                name in converted and node.lineno < call.lineno
            ):
                if (unqualified_name(error) or "").endswith(("Error", "Exception")):
                    return True
            case _:
                pass
    return False


def _reads_attribute_or_owner(node: ast.AST, value: ast.Attribute, owner: str) -> bool:
    match node:
        case ast.Attribute(value=ast.Name(id=name), attr=attribute):
            return node is not value and name == owner and attribute == value.attr
        case _:
            return any(
                isinstance(child, ast.Name) and child.id == owner and isinstance(child.ctx, ast.Load)
                for child in children(node)
            )


def _reason(checked: ast.expr, contracts: DeclaredContracts) -> _Reason | None:
    unit = contracts.unit
    symbol = contracts.project.resolve(unit, checked) if unit is not None else None
    for _ in range(_MAXIMUM_REEXPORTS):
        if symbol is None or (owner := contracts.project.source_unit(symbol.module)) is None or owner.tree is None:
            return None
        declared = [node for node in owner.tree.body if isinstance(node, ast.ClassDef) and node.name == symbol.name]
        if declared:
            return _declared_reason(declared[0], owner, contracts) if len(declared) == 1 else None
        symbol = owner.imports.get(symbol.name)
    return None


def _declared_reason(record: ast.ClassDef, owner: SourceUnit, contracts: DeclaredContracts) -> _Reason | None:
    imports = contracts.imports_for(owner)
    if not (
        any(_is_dataclass(decorator, imports) for decorator in record.decorator_list)
        or contracts.project.class_inherits_from(owner, record.name, MODEL_BASES | _NAMED_TUPLES)
    ):
        return None
    return next((_Reason(record.name, field) for field in _required_reasons(record, imports)), None)


def _is_dataclass(decorator: ast.expr, imports: ImportIndex) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    return imports.resolved_qualified_name(target) in {"dataclasses.dataclass", "pydantic.dataclasses.dataclass"}


def _required_reasons(record: ast.ClassDef, imports: ImportIndex) -> Iterator[str]:
    for statement in record.body:
        match statement:
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=value):
                if _REASON.fullmatch(name) and _is_required(value) and _says_which(annotation, imports):
                    yield name
            case _:
                pass


def _is_ellipsis(value: ast.expr) -> bool:
    return isinstance(value, ast.Constant) and value.value is ...


def _is_required(value: ast.expr | None) -> bool:
    match value:
        case ast.Constant() if _is_ellipsis(value):
            return True
        case ast.Call(func=function, args=arguments, keywords=options) if all(map(_is_ellipsis, arguments)):
            return unqualified_name(function) in {"Field", "field"} and all(
                option.arg not in _DEFAULTS for option in options
            )
        case None:
            return True
        case _:
            return False


def _says_which(annotation: ast.expr, imports: ImportIndex) -> bool:
    unquoted = _unquoted(annotation)
    return unquoted is not None and not _may_say_nothing(unquoted, imports)


def _unquoted(annotation: ast.expr) -> ast.expr | None:
    if not (isinstance(annotation, ast.Constant) and isinstance(annotation.value, str)):
        return annotation
    try:
        return ast.parse(annotation.value, mode="eval").body
    except SyntaxError:
        return None


def _may_say_nothing(annotation: ast.expr, imports: ImportIndex) -> bool:
    for node in walk_ast(annotation):
        match node:
            case ast.Call(func=function, keywords=options) if unqualified_name(function) == "Field" and any(
                option.arg in _DEFAULTS for option in options
            ):
                return True
            case ast.Constant(value=None):
                return True
            case ast.Name() | ast.Attribute() if imports.resolved_symbol(node, sources=TYPING_SOURCES) in {
                "ClassVar",
                "Optional",
            }:
                return True
            case ast.Subscript(value=wrapper, slice=choices) if not isinstance(choices, ast.Tuple):
                if imports.resolved_symbol(wrapper, sources=TYPING_SOURCES) == "Literal":
                    return True
            case _:
                pass
    return False
