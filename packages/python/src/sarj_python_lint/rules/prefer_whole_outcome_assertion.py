import ast
from enum import Enum, auto
from itertools import takewhile
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import statement_blocks, walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name, unqualified_name
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, DeclaredContracts
from sarj_python_lint.rules._declared_records import declared_class, is_dataclass
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._declared_records import DeclaredRecord
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._project_index import SourceUnit


_MAXIMUM_BASES: Final = 8
_MAXIMUM_ALIASES: Final = 8
_CUSTOM_CONSTRUCTION: Final = frozenset({"__eq__", "__init__", "__new__", "__post_init__", "model_post_init"})
_CONVERTING_OPTIONS: Final = frozenset(
    {
        "alias_generator",
        "str_strip_whitespace",
        "str_to_lower",
        "str_to_upper",
        "strip_whitespace",
        "to_lower",
        "to_upper",
    }
)
_VALIDATORS: Final = frozenset(
    {
        "AfterValidator",
        "BeforeValidator",
        "PlainValidator",
        "WrapValidator",
        "field_validator",
        "model_validator",
        "root_validator",
        "validator",
    }
)
_PLAIN_FIELD_OPTIONS: Final = frozenset(
    {"default", "default_factory", "description", "ge", "gt", "le", "lt", "max_length", "min_length", "pattern", "repr"}
)
_PLAIN_METADATA: Final = frozenset(
    {
        "Discriminator",
        "Field",
        "Ge",
        "Gt",
        "Le",
        "Len",
        "Lt",
        "MaxLen",
        "MinLen",
        "StringConstraints",
        "Tag",
        "WithJsonSchema",
    }
)
_LOOSE_EXPECTATIONS: Final = frozenset({"ANY", "approx"})

_PATH: Final = "tests/test_booking.py"
_TEST: Final = (
    "from dataclasses import dataclass\n\nfrom app.booking import book\n\n\n"
    "@dataclass(frozen=True)\nclass Refused:\n    reason: str\n    seat: str\n\n\n"
    "def test_a_taken_seat_is_refused() -> None:\n"
    '    result = book("4A", taken={"4A"})\n\n'
)


class _FieldKind(Enum):
    CLASS_VARIABLE = auto()
    TAG = auto()
    FLAG = auto()
    VALUE = auto()


class _FieldCheck(NamedTuple):
    assertion: ast.Assert
    field: str
    expected: ast.expr
    is_flag: bool = False


class _Outcome(NamedTuple):
    type_check: ast.Assert
    value: ast.Name | ast.Attribute
    type: ast.expr
    fields: Sequence[_FieldCheck]


@final
class PreferWholeOutcomeAssertion(ProjectRule):
    id = "prefer-whole-outcome-assertion"
    code = "SARJ853"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Compare a returned record as a whole instead of checking its type and then every field.",
        rationale=(
            "`assert result == Refused(reason=..., seat=...)` says in one line what an `isinstance` check and one "
            "assertion per field say in several. A failure shows all fields at once, and the test also starts to fail "
            "when the record gets a new field that it does not mention."
        ),
        remediation="Build the expected record and compare it: `assert result == Refused(reason=..., seat=...)`.",
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Reports `assert isinstance(x, T)` in a collected pytest test when the next statements are "
                "`assert x.field == value` (`is` with True, False or None, and a bare `x.flag` or `not x.flag` "
                "of a `bool` count too), they cover every field of `T` once, and the test reads `x` nowhere else. A field that the test leaves out silences the rule, unless its type "
                "is a `Literal` with one value and it has a default."
            ),
            (
                "`T` must resolve to one top-level Pydantic model or dataclass in the project whose bases are all known. "
                "A NamedTuple is not reported, because it also equals a plain tuple. Neither is a class with its own "
                "`__eq__`, `__init__`, `__post_init__`, validator or string conversion, also through a type alias, because its constructor can change the expected value and "
                "hide a fault in that code, nor one with `eq=False`, extra fields, or a field with an alias, `compare=False` or "
                "`init=False`, or an expected value that uses `approx` or `ANY`."
            ),
            (
                "The edit is a suggestion: the whole comparison rejects a subclass of `T`, compares True and 1 as equal, "
                "and a model validates or converts the expected values. A type checker can ask for a narrower expected value. "
                "It is not offered when a comment is between the assertions."
            ),
        ),
        examples={
            "type-then-fields": RuleExample(
                title="Three assertions describe one refusal",
                outcome=ExampleOutcome.MATCH,
                files={
                    _PATH: _TEST
                    + "    assert isinstance(result, Refused)\n"
                    + '    assert result.reason == "taken"\n    assert result.seat == "4A"\n'
                },
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "whole-value": RuleExample(
                title="One comparison states the refusal",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _TEST + '    assert result == Refused(reason="taken", seat="4A")\n'},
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
            or not is_test_path(context.path)
            or not context.imports.builtin_is_unshadowed("isinstance")
        ):
            return []
        contracts = DeclaredContracts(context)
        return [
            _diagnostic(self.code, outcome, context)
            for function in collected_tests(context.tree.body)
            for statements in statement_blocks(function.body)
            for outcome in _outcomes(statements)
            if not _is_rebound(root_name(outcome.type), function, contracts)
            and _reads(outcome.value, function) == len(outcome.fields) + 1
            and _covers_every_field(outcome, contracts)
        ]


def _outcomes(statements: Sequence[ast.stmt]) -> Iterator[_Outcome]:
    for position, statement in enumerate(statements):
        match statement:
            case ast.Assert(
                test=ast.Call(
                    func=ast.Name(id="isinstance"),
                    args=[ast.Name() | ast.Attribute() as value, ast.Name() | ast.Attribute() as checked],
                    keywords=[],
                ),
                msg=None,
            ):
                following = (_field_check(later, ast.dump(value)) for later in statements[position + 1 :])
                fields = [check for check in takewhile(lambda check: check is not None, following) if check is not None]
                if fields and len({check.field for check in fields}) == len(fields):
                    yield _Outcome(statement, value, checked, fields)
            case _:
                pass


def _field_check(statement: ast.stmt, value: str) -> _FieldCheck | None:
    match statement:
        case ast.Assert(
            test=ast.Compare(left=ast.Attribute(value=owner, attr=field), ops=[operator], comparators=[expected]),
            msg=None,
        ) if _is_exact(operator, expected):
            pass
        case ast.Assert(test=ast.Attribute(value=owner, attr=field), msg=None):
            return _flag_check(statement, owner, field, value, expected=True)
        case ast.Assert(test=ast.UnaryOp(op=ast.Not(), operand=ast.Attribute(value=owner, attr=field)), msg=None):
            return _flag_check(statement, owner, field, value, expected=False)
        case _:
            return None
    return _FieldCheck(statement, field, expected) if ast.dump(owner) == value else None


def _flag_check(
    statement: ast.Assert, owner: ast.expr, field: str, value: str, *, expected: bool
) -> _FieldCheck | None:
    if ast.dump(owner) != value:
        return None
    return _FieldCheck(statement, field, ast.Constant(value=expected), is_flag=True)


def _is_exact(operator: ast.cmpop, expected: ast.expr) -> bool:
    match operator, expected:
        case ast.Is(), ast.Constant(value=True | False | None):
            return True
        case ast.Eq(), _:
            return not any(
                isinstance(node, ast.NamedExpr | ast.Yield | ast.YieldFrom)
                or (isinstance(node, ast.Name | ast.Attribute) and unqualified_name(node) in _LOOSE_EXPECTATIONS)
                for node in walk_ast(expected)
            )
        case _:
            return False


def _is_rebound(
    name: str | None, function: ast.FunctionDef | ast.AsyncFunctionDef, contracts: DeclaredContracts
) -> bool:
    parameters = [*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs]
    return any(parameter.arg == name for parameter in parameters) or any(
        name in contracts.bound_names(statement) for statement in function.body
    )


def _reads(value: ast.Name | ast.Attribute, function: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    same = ast.dump(value)
    return sum(isinstance(node, type(value)) and ast.dump(node) == same for node in walk_ast(function))


def _covers_every_field(outcome: _Outcome, contracts: DeclaredContracts) -> bool:
    record = declared_class(outcome.type, contracts.unit, contracts) if contracts.unit is not None else None
    fields = _record_fields(record, contracts) if record is not None else None
    if fields is None:
        return False
    compared = {check.field for check in outcome.fields}
    return all(
        check.field in fields and (not check.is_flag or fields[check.field] is _FieldKind.FLAG)
        for check in outcome.fields
    ) and all(name in compared or kind is _FieldKind.TAG for name, kind in fields.items())


def _record_fields(
    record: DeclaredRecord, contracts: DeclaredContracts, *, seen: AbstractSet[ast.ClassDef] = frozenset()
) -> Mapping[str, _FieldKind] | None:
    if record.declaration in seen or len(seen) >= _MAXIMUM_BASES or not _has_plain_equality(record, contracts):
        return None
    is_record = any(is_dataclass(decorator, record.imports) for decorator in record.declaration.decorator_list)
    fields: dict[str, _FieldKind] = {}
    for base in reversed(record.declaration.bases):
        origin = base.value if isinstance(base, ast.Subscript) else base
        if record.imports.resolved_symbol(origin, sources=TYPING_SOURCES) == "Generic":
            continue
        if record.imports.resolved_qualified_name(origin) not in MODEL_BASES:
            parent = declared_class(origin, record.owner, contracts)
            inherited = (
                _record_fields(parent, contracts, seen={*seen, record.declaration}) if parent is not None else None
            )
            if inherited is None:
                return None
            fields |= inherited
        is_record = True
    return fields | _own_fields(record) if is_record else None


def _has_plain_equality(record: DeclaredRecord, contracts: DeclaredContracts) -> bool:
    return (
        all(
            _is_plain_dataclass(decorator)
            for decorator in record.declaration.decorator_list
            if is_dataclass(decorator, record.imports)
        )
        and not _has_changing_options(record.declaration.keywords)
        and all(_is_plain_member(statement, record, contracts) for statement in record.declaration.body)
    )


def _is_plain_member(statement: ast.stmt, record: DeclaredRecord, contracts: DeclaredContracts) -> bool:
    match statement:
        case ast.FunctionDef(name=name, decorator_list=decorators):
            return name not in _CUSTOM_CONSTRUCTION and not any(map(_names_validator, decorators))
        case (
            ast.Assign(targets=[ast.Name(id="model_config")], value=options)
            | ast.AnnAssign(target=ast.Name(id="model_config"), value=options)
        ):
            return _is_plain_config(options, record)
        case ast.Assign(targets=[ast.Name(id=name)]) if name in _CUSTOM_CONSTRUCTION:
            return False
        case ast.Assign(value=ast.Call(func=factory)):
            return unqualified_name(factory) != "PrivateAttr"
        case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=default):
            return _field_kind(annotation, default, record.imports) is _FieldKind.CLASS_VARIABLE or (
                not name.startswith("_")
                and _is_plain_field(annotation, default)
                and not _names_init_only(annotation)
                and not _may_convert(annotation, record.owner, contracts)
            )
        case _:
            return True


def _names_validator(expression: ast.expr) -> bool:
    return any(
        isinstance(node, ast.Name | ast.Attribute) and unqualified_name(node) in _VALIDATORS
        for node in walk_ast(expression)
    )


def _may_convert(annotation: ast.expr, unit: SourceUnit, contracts: DeclaredContracts, *, depth: int = 0) -> bool:
    if depth > _MAXIMUM_ALIASES or _names_validator(annotation):
        return True
    for node in walk_ast(annotation):
        match node:
            case ast.Call(func=metadata, keywords=options) if unqualified_name(metadata) not in _PLAIN_METADATA or any(
                option.arg in _CONVERTING_OPTIONS for option in options
            ):
                return True
            case ast.Constant(value=str() as text) if text.isidentifier():
                alias = contracts.alias_value(ast.Name(text, ast.Load()), unit)
            case ast.Name() | ast.Attribute():
                alias = contracts.alias_value(node, unit)
            case _:
                continue
        if alias is not None and _may_convert(alias.expression, alias.unit, contracts, depth=depth + 1):
            return True
    return False


def _own_fields(record: DeclaredRecord) -> dict[str, _FieldKind]:
    return {
        statement.target.id: kind
        for statement in record.declaration.body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
        and statement.target.id != "model_config"
        and (kind := _field_kind(statement.annotation, statement.value, record.imports))
        is not _FieldKind.CLASS_VARIABLE
    }


def _is_plain_dataclass(decorator: ast.expr) -> bool:
    return not isinstance(decorator, ast.Call) or all(
        option.arg in {"frozen", "slots", "kw_only", "repr", "order"} for option in decorator.keywords
    )


def _is_plain_config(options: ast.expr | None, record: DeclaredRecord) -> bool:
    if isinstance(options, ast.Name) and record.owner.tree is not None:
        shared = [
            statement.value
            for statement in record.owner.tree.body
            if (isinstance(statement, ast.Assign) and ast.dump(statement.targets[0]) == _stored(options.id))
            or (isinstance(statement, ast.AnnAssign) and ast.dump(statement.target) == _stored(options.id))
        ]
        options = shared[0] if len(shared) == 1 else None
    return isinstance(options, ast.Call) and not options.args and not _has_changing_options(options.keywords)


def _stored(name: str) -> str:
    return ast.dump(ast.Name(name, ast.Store()))


def _has_changing_options(options: Sequence[ast.keyword]) -> bool:
    return any(
        option.arg is None
        or option.arg in _CONVERTING_OPTIONS
        or (option.arg == "extra" and not (isinstance(option.value, ast.Constant) and option.value.value != "allow"))
        for option in options
    )


def _is_plain_field(annotation: ast.expr, default: ast.expr | None) -> bool:
    calls = [node for node in walk_ast(annotation) if isinstance(node, ast.Call)]
    if isinstance(default, ast.Call):
        calls.append(default)
    return all(
        option.arg in _PLAIN_FIELD_OPTIONS
        for call in calls
        if unqualified_name(call.func) in {"Field", "field"}
        for option in call.keywords
    )


def _names_init_only(annotation: ast.expr) -> bool:
    return any(
        isinstance(node, ast.Name | ast.Attribute) and unqualified_name(node) == "InitVar"
        for node in walk_ast(annotation)
    )


def _field_kind(annotation: ast.expr, default: ast.expr | None, imports: ImportIndex) -> _FieldKind:
    wrapper = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    match imports.resolved_symbol(wrapper, sources=TYPING_SOURCES), annotation:
        case "ClassVar", _:
            return _FieldKind.CLASS_VARIABLE
        case "Literal", ast.Subscript(slice=choice) if default is not None and not isinstance(choice, ast.Tuple):
            return _FieldKind.TAG
        case _, ast.Name(id="bool"):
            return _FieldKind.FLAG
        case _:
            return _FieldKind.VALUE


def _diagnostic(code: str, outcome: _Outcome, context: PythonFileContext) -> Diagnostic:
    check, last = outcome.type_check, outcome.fields[-1].assertion
    value, name = ast.unparse(outcome.value), unqualified_name(outcome.type)
    example = ", ".join(f"{field.field}=..." for field in outcome.fields)
    return Diagnostic(
        context.path,
        check.lineno,
        check.col_offset + 1,
        code,
        f"These assertions check the type and every field of `{value}`. "
        f"Compare the whole value: `assert {value} == {name}({example})`.",
        severity=Severity.WARNING,
        fixes=_suggestion(outcome, last, context),
    )


def _suggestion(outcome: _Outcome, last: ast.Assert, context: PythonFileContext) -> tuple[Fix, ...]:
    check, source = outcome.type_check, context.source
    if (
        last.end_lineno is None
        or last.end_col_offset is None
        or not comment_line_numbers(source).isdisjoint(range(check.lineno, last.end_lineno + 1))
    ):
        return ()
    arguments = ", ".join(f"{field.field}={_written(field, source)}" for field in outcome.fields)
    replacement = f"assert {ast.unparse(outcome.value)} == {ast.unparse(outcome.type)}({arguments})"
    edit = TextEdit(check.lineno, check.col_offset + 1, last.end_lineno, last.end_col_offset + 1, replacement)
    return (Fix("Compare the whole value", AutofixPolicy.SUGGESTION, python_source_hash(source), (edit,)),)


def _written(field: _FieldCheck, source: str) -> str:
    segment = None if field.is_flag else ast.get_source_segment(source, field.expected)
    return segment or ast.unparse(field.expected)
