import ast
from collections import deque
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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_PAIR: Final = 2
_BOOL_NAMES: Final = frozenset({"bool", "StrictBool"})
_CONSTRUCTION_METHODS: Final = frozenset({"__init__", "__post_init__", "__attrs_post_init__", "model_post_init"})
_VALIDATOR_DECORATORS: Final = frozenset({"model_validator", "field_validator", "root_validator", "validator"})
_CHECK_VERBS: Final = frozenset({"check", "validate", "verify"})
_PATH: Final = "app/exports.py"
_BAD: Final = """\
from typing import Self

from pydantic import BaseModel, model_validator


class ExportEntry(BaseModel):
    name: str
    upload_started: bool = False
    upload_pending: bool = False

    @model_validator(mode="after")
    def check_upload(self) -> Self:
        if self.upload_pending and not self.upload_started:
            raise ValueError("a pending upload requires a started upload")
        return self
"""
_GOOD: Final = """\
from typing import Literal

from pydantic import BaseModel


class ExportEntry(BaseModel):
    name: str
    upload: Literal["not_started", "pending", "settled"] = "not_started"
"""
_NEGATIVE: Final = """\
from dataclasses import dataclass
from typing import Self

from pydantic import BaseModel, model_validator


@dataclass
class Ledger:
    room_created: bool = False
    rule_created: bool = False


class Webhook(BaseModel):
    enabled: bool = False
    url: str | None = None

    @model_validator(mode="after")
    def check_url(self) -> Self:
        if self.enabled and self.url is None:
            raise ValueError("an enabled webhook needs a URL")
        return self
"""


@dataclass(frozen=True, slots=True)
class _FlagTerm:
    name: str
    negated: bool

    def render(self) -> str:
        return f"not self.{self.name}" if self.negated else f"self.{self.name}"


@dataclass(frozen=True, slots=True)
class _Guard:
    node: ast.If
    first: _FlagTerm
    second: _FlagTerm


@dataclass(frozen=True, slots=True)
class _Dependent:
    flag: str
    field: str


@dataclass(frozen=True, slots=True)
class _ScopedStatement:
    node: ast.AST
    scope: ast.FunctionDef | ast.AsyncFunctionDef


@final
class NoGuardedFlagPair(Rule):
    id = "no-guarded-flag-pair"
    code = "SARJ739"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Replace two bool fields that a raise forbids in one combination with one three-state field.",
        rationale=(
            "Two bool fields hold four combinations. When the class raises on one of them "
            "(`if self.pending and not self.started: raise`), the record really has three states, and the fourth "
            "stays representable: every constructor, copy and deserializer can build it, and only the runtime guard "
            "stops it. Readers also have to combine both flags to learn which state they hold."
        ),
        remediation=(
            "Replace both flags with one `Literal[...]` or `StrEnum` field naming the three legal states (for "
            "example `not_started | pending | settled`), or a union of frozen state records when a state carries "
            "data, and drop the guard. For a persisted or published shape, accept the old pair on input until "
            "every stored document has been rewritten."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "A flag is a class-body field annotated `bool`, `StrictBool` or `pydantic.StrictBool`, alone or inside "
                "`Annotated[...]`, or a top-level `self.<name>` assignment in `__init__` with one of those annotations, "
                "a literal `True` or `False` value, or a parameter with one of those annotations."
            ),
            (
                "Reported on an `if` whose body raises directly and whose test is an `and` of exactly two different "
                "flags, alone or as one side of an `or`, or on a top-level `if` that tests one flag and starts with an "
                "`if` that tests the other. Each term is "
                "`self.<flag>`, `not self.<flag>`, or `self.<flag> is True` or `self.<flag> is False`. A nested "
                "function must capture the method's `self` parameter. Chains of three or more terms, conditions "
                "involving non-bool fields, flags read from other receivers and guards that return instead of raising "
                "are not reported. An `and` guard under an outer condition is reported without reading that condition. Tests "
                "and generated files are skipped."
            ),
            (
                "Only a method that checks the record counts: `__init__`, `__post_init__`, `__attrs_post_init__`, "
                "`model_post_init`, a "
                "Pydantic or attrs validator, or a method whose name starts with the word `check`, `validate` "
                "or `verify`. Any other method is read as refusing one call, since the record may still "
                "legally hold that combination; a check in a differently named helper is therefore missed."
            ),
        ),
        examples={
            "pending-requires-started": RuleExample(
                title="A validator forbids one combination of two bool fields",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "one-state-field": RuleExample(
                title="One Literal field names the three legal states",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "independent-flags": RuleExample(
                title="Independent flags and a flag guarding a nullable payload",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _NEGATIVE},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            (tree := context.tree) is None
            or context.generated
            or is_test_path(context.path)
            or "raise" not in context.source
        ):
            return []
        findings: list[Diagnostic] = []
        for node in walk_ast(tree):
            if not isinstance(node, ast.ClassDef) or len(flags := _flags(node)) < _PAIR:
                continue
            seen: set[frozenset[str]] = set()
            for guard in _guards(node, flags, context):
                pair = frozenset({guard.first.name, guard.second.name})
                if pair in seen or context.suppressions.is_suppressed(guard.node.lineno, self.code):
                    continue
                seen.add(pair)
                findings.append(self._diagnostic(context, node, guard, _dependent_field(context, node, pair, flags)))
        return findings

    def _diagnostic(
        self, context: PythonFileContext, cls: ast.ClassDef, guard: _Guard, dependent: _Dependent | None
    ) -> Diagnostic:
        advice = (
            ""
            if dependent is None
            else f" Because `{dependent.field}` depends on `{dependent.flag}`, use a discriminated union of one frozen model "
            "per state that carries the fields valid in it: a bare Literal would leave that check as a cross-field "
            "validator."
        )
        return Diagnostic(
            path=context.path,
            line=guard.node.lineno,
            col=guard.node.col_offset + 1,
            code=self.code,
            severity=Severity.ERROR,
            message=(
                f"`{cls.name}` keeps `{guard.first.name}` and `{guard.second.name}` as two bools and raises on "
                f"`{guard.first.render()} and {guard.second.render()}`: the three legal combinations are one state. Replace "
                "both with one Literal or StrEnum field (or a union of frozen state records) and drop the guard."
            )
            + advice,
        )


def _flags(cls: ast.ClassDef) -> frozenset[str]:
    names: set[str] = set()
    for statement in cls.body:
        match statement:
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation) if _is_bool_annotation(annotation):
                names.add(name)
            case ast.FunctionDef(name="__init__") as method:
                names.update(_init_flags(method))
            case _:
                pass
    return frozenset(names)


def _is_bool_annotation(annotation: ast.expr) -> bool:
    match annotation:
        case ast.Name(id=name):
            return name in _BOOL_NAMES
        case ast.Attribute(value=ast.Name(id="pydantic"), attr="StrictBool"):
            return True
        case ast.Subscript(
            value=ast.Name(id="Annotated") | ast.Attribute(attr="Annotated"), slice=ast.Tuple(elts=[annotated, *_])
        ):
            return _is_bool_annotation(annotated)
        case _:
            return False


def _init_flags(method: ast.FunctionDef) -> Iterator[str]:
    parameters = {
        argument.arg
        for argument in (*method.args.posonlyargs, *method.args.args, *method.args.kwonlyargs)
        if argument.annotation is not None and _is_bool_annotation(argument.annotation)
    }
    for statement in method.body:
        match statement:
            case ast.Assign(
                targets=[ast.Attribute(value=ast.Name(id="self"), attr=name)], value=ast.Name(id=parameter)
            ) if parameter in parameters:
                yield name
            case ast.Assign(
                targets=[ast.Attribute(value=ast.Name(id="self"), attr=name)], value=ast.Constant(value=bool())
            ):
                yield name
            case ast.AnnAssign(
                target=ast.Attribute(value=ast.Name(id="self"), attr=name),
                annotation=annotation,
                value=ast.expr() as value,
            ) if _is_bool_annotation(annotation) or (isinstance(value, ast.Constant) and isinstance(value.value, bool)):
                yield name
            case _:
                pass


def _guards(cls: ast.ClassDef, flags: frozenset[str], context: PythonFileContext) -> Iterator[_Guard]:
    for method in cls.body:
        if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) or not _checks_record(method):
            continue
        for statement in _method_statements(method):
            if isinstance(statement.node, ast.If) and (
                statement.scope is method or _captures_receiver(context, method, statement.scope)
            ):
                yield from _forbidden_pairs(statement.node, statement.scope, flags)


def _checks_record(method: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return (
        method.name in _CONSTRUCTION_METHODS
        or method.name.lstrip("_").partition("_")[0] in _CHECK_VERBS
        or any(_is_validator_decorator(decorator) for decorator in method.decorator_list)
    )


def _is_validator_decorator(decorator: ast.expr) -> bool:
    match decorator.func if isinstance(decorator, ast.Call) else decorator:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name in _VALIDATOR_DECORATORS
        case _:
            return False


def _method_statements(method: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[_ScopedStatement]:
    pending = deque(_ScopedStatement(statement, method) for statement in method.body)
    while pending:
        statement = pending.popleft()
        scope = statement.scope
        match statement.node:
            case ast.ClassDef():
                continue
            case ast.FunctionDef() | ast.AsyncFunctionDef() as function:
                scope = function
            case _:
                yield statement
        pending.extend(
            _ScopedStatement(child, scope)
            for child in child_nodes(statement.node)
            if isinstance(child, ast.stmt | ast.ExceptHandler | ast.match_case)
        )


def _captures_receiver(
    context: PythonFileContext,
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    scope: ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    positional = method.args.posonlyargs or method.args.args
    return (
        bool(positional)
        and positional[0].arg == "self"
        and context.runtime_bindings.lookup(scope, "self") == (positional[0],)
    )


def _dependent_field(
    context: PythonFileContext, cls: ast.ClassDef, pair: frozenset[str], flags: frozenset[str]
) -> _Dependent | None:
    for method in cls.body:
        if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for statement in _method_statements(method):
            if statement.scope is not method and not _captures_receiver(context, method, statement.scope):
                continue
            if (dependent := _guarded_nullable_dependency(statement.node, pair, flags)) is not None:
                return dependent
    return None


def _guarded_nullable_dependency(node: ast.AST, pair: frozenset[str], flags: frozenset[str]) -> _Dependent | None:
    match node:
        case ast.If(test=ast.BoolOp(op=ast.And(), values=[left, right]), body=body) if any(
            isinstance(item, ast.Raise) for item in body
        ):
            for flag, other in ((left, right), (right, left)):
                term = _term(flag, flags)
                if term is not None and term.name in pair and (field := _none_check(other, flags)) is not None:
                    return _Dependent(term.name, field)
        case _:
            pass
    return None


def _none_check(value: ast.expr, flags: frozenset[str]) -> str | None:
    match value:
        case ast.Compare(
            left=ast.Attribute(value=ast.Name(id="self"), attr=name),
            ops=[ast.Is() | ast.IsNot()],
            comparators=[ast.Constant(value=None)],
        ) if name not in flags:
            return name
        case _:
            return None


def _forbidden_pairs(
    node: ast.If, scope: ast.FunctionDef | ast.AsyncFunctionDef, flags: frozenset[str]
) -> Iterator[_Guard]:
    if _raises(node):
        for alternative in _alternatives(node.test):
            match alternative:
                case ast.BoolOp(op=ast.And(), values=[left, right]):
                    yield from _guard(node, _term(left, flags), _term(right, flags))
                case _:
                    pass
        return
    inner = node.body[0]
    unconditional = node in scope.body
    if unconditional and isinstance(inner, ast.If) and _raises(inner):
        yield from _guard(inner, _term(node.test, flags), _term(inner.test, flags))


def _raises(node: ast.If) -> bool:
    return any(isinstance(statement, ast.Raise) for statement in node.body)


def _alternatives(test: ast.expr) -> Sequence[ast.expr]:
    match test:
        case ast.BoolOp(op=ast.Or(), values=values):
            return values
        case _:
            return [test]


def _guard(node: ast.If, first: _FlagTerm | None, second: _FlagTerm | None) -> Iterator[_Guard]:
    if first is not None and second is not None and first.name != second.name:
        yield _Guard(node, first, second)


def _term(value: ast.expr, flags: frozenset[str]) -> _FlagTerm | None:
    match value:
        case ast.UnaryOp(op=ast.Not(), operand=ast.Attribute(value=ast.Name(id="self"), attr=name)) if name in flags:
            return _FlagTerm(name, negated=True)
        case ast.Attribute(value=ast.Name(id="self"), attr=name) if name in flags:
            return _FlagTerm(name, negated=False)
        case ast.Compare(
            left=ast.Attribute(value=ast.Name(id="self"), attr=name),
            ops=[ast.Is()],
            comparators=[ast.Constant(value=bool() as literal)],
        ) if name in flags:
            return _FlagTerm(name, negated=not literal)
        case _:
            return None
