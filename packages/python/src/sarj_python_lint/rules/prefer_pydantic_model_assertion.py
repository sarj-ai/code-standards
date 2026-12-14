from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._annotation_semantics import module_rebindings
from sarj_python_lint.rules._ast_index import statement_blocks
from sarj_python_lint.rules._declared_contracts import (
    MODEL_BASES,
    SETTINGS_BASES,
    DeclaredContracts,
    ordinary_pytest_test,
)
from sarj_python_lint.rules._domain_boundaries import NEW_TYPE_ORIGINS
from sarj_python_lint.rules._nominal_project import nominal_factory_call
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._declared_contracts import DeclaredClass
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._project_index import SourceUnit


_MIN_FIELDS = 2
_MODEL = "from pydantic import BaseModel\nclass User(BaseModel):\n    id: int\n    name: str\n"
_IDENTITY_MODEL = _MODEL + "    active: bool\n"
type _ScalarType = type[int | str]
_SCALAR_TYPES: Final[Mapping[str, _ScalarType]] = {"int": int, "str": str}
_DUMP_HOOKS = frozenset({"model_dump", "model_post_init"})
_CONFIG_OPTIONS = frozenset({"extra", "frozen", "strict"})


@final
class PreferPydanticModelAssertion(ProjectRule):
    id = "prefer-pydantic-model-assertion"
    code = "SARJ527"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Compare a Pydantic model or an explicit field projection instead of consecutive property assertions.",
        rationale="Consecutive assertions on the same model scatter one expected record across statements and obscure which fields form the test's contract.",
        remediation="Prefer 'assert result == ExpectedModel(...)' for the complete contract, or 'assert result.model_dump(include={...}) == {...}' for an intentional subset. Keep any needed None guard. Preserve identity, approximate comparisons, custom serialization and private-attribute semantics; do not fill irrelevant fields or use model_construct/model_copy to bypass validation.",
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only consecutive plain equality or bool/None identity assertions on two distinct declared fields of a source-proven Pydantic model are considered. Models are resolved through declared parameter/local/return annotations and simple construction/validation calls. Fields inherited through a single source-visible base chain are included; ambiguous multiple inheritance is not expanded. Plain properties, private attributes, model_config and ClassVar type wrappers are excluded; Annotated metadata does not turn a data field into a class variable; Final annotations are conservatively excluded as well. Unknown receivers, non-model objects, calls in expected values, assertion messages, repeated fields, nested attributes and custom comparison operators are excluded.",
            "Errors require equality to proven string or integer values on plain fields of a direct BaseModel subclass with standard serialization. String and integer NewTypes and optional fields with ordinary defaults qualify. Identity checks, unresolved types, inherited fields and custom serialization remain advisory. There is no automatic rewrite.",
        ),
        examples={
            "scattered-fields": RuleExample(
                title="Two assertions describe one expected model",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_user.py": _MODEL
                    + "def test_user(result: User):\n    assert result.id == 1\n    assert result.name == 'Alice'\n"
                },
                focus_path="tests/test_user.py",
                expected_count=1,
                public=True,
            ),
            "explicit-projection": RuleExample(
                title="One assertion states the selected field contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_user.py": _MODEL
                    + "def test_user(result: User):\n    assert result.model_dump(include={'id', 'name'}) == {'id': 1, 'name': 'Alice'}\n"
                },
                focus_path="tests/test_user.py",
                expected_count=0,
                public=True,
            ),
            "identity-fields": RuleExample(
                scenario="identity",
                title="An identity comparison keeps the warning severity",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_user.py": (
                        _IDENTITY_MODEL
                        + "def test_user(result: User):\n    assert result.active is True\n    assert result.name == 'Alice'\n"
                    ),
                },
                focus_path="tests/test_user.py",
                expected_count=1,
                public=True,
            ),
            "explicit-identity": RuleExample(
                scenario="identity",
                title="One assertion keeps the boolean identity check",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_user.py": (
                        _IDENTITY_MODEL
                        + "def test_user(result: User):\n    assert result.active is True and result.name == 'Alice'\n"
                    ),
                },
                focus_path="tests/test_user.py",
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
        findings: list[Diagnostic] = []
        for function in collected_tests(context.tree.body):
            if not ordinary_pytest_test(function, context):
                continue
            for statements in statement_blocks(function.body):
                for run in _assertion_runs(statements, context):
                    _report(context, contracts, run, findings, self.code)
        return findings


def _assertion_runs(
    statements: Sequence[ast.stmt], context: PythonFileContext
) -> Iterator[list[tuple[ast.Assert, ast.Attribute]]]:
    run: list[tuple[ast.Assert, ast.Attribute]] = []
    for statement in [*statements, ast.Pass()]:
        field = _asserted_field(statement, context)
        if field is None or (run and ast.dump(field.value) != ast.dump(run[0][1].value)):
            yield run
            run = []
        if field is not None and isinstance(statement, ast.Assert):
            run.append((statement, field))


def _asserted_field(statement: ast.stmt, context: PythonFileContext) -> ast.Attribute | None:
    if not isinstance(statement, ast.Assert) or statement.msg is not None:
        return None
    comparison = statement.test
    if not isinstance(comparison, ast.Compare) or len(comparison.ops) != 1:
        return None
    field, expected = comparison.left, comparison.comparators[0]
    if not isinstance(field, ast.Attribute) or not isinstance(field.value, ast.Name):
        return None
    operator = comparison.ops[0]
    if isinstance(operator, ast.Is):
        if not _boolean_or_none(expected, context):
            return None
    elif not isinstance(operator, ast.Eq) or not isinstance(expected, ast.Constant | ast.Name):
        return None
    return field


def _boolean_or_none(expected: ast.expr, context: PythonFileContext) -> bool:
    match expected:
        case ast.Constant():
            return expected.value is None or isinstance(expected.value, bool)
        case ast.Name():
            binding = context.static_resource_provenance.binding(expected.id, expected)
            return (
                isinstance(binding, ast.arg)
                and isinstance(binding.annotation, ast.Name)
                and binding.annotation.id == "bool"
                and context.imports.builtin_is_unshadowed("bool")
            )
        case _:
            pass
    return False


def _report(
    context: PythonFileContext,
    contracts: DeclaredContracts,
    run: Sequence[tuple[ast.Assert, ast.Attribute]],
    findings: list[Diagnostic],
    code: str,
) -> None:
    fields = {field.attr for _, field in run}
    if len(fields) < _MIN_FIELDS or len(fields) != len(run):
        return
    model = contracts.value(run[0][1].value)
    if model is None or not contracts.inherits(model, MODEL_BASES | SETTINGS_BASES):
        return
    declared = contracts.model_fields(model, inherited=True)
    if not fields <= declared.keys():
        return
    first = run[0][0]
    selected = ", ".join(repr(field) for field in sorted(fields))
    severity = Severity.ERROR if _plain_projection(contracts, model, run, declared, fields) else Severity.WARNING
    findings.append(
        Diagnostic(
            context.path,
            first.lineno,
            first.col_offset + 1,
            code,
            f"Compare one expected model, or use model_dump(include={{{selected}}}) for these selected fields; preserve any None guard and comparison semantics.",
            severity=severity,
        )
    )


def _plain_projection(
    contracts: DeclaredContracts,
    model: DeclaredClass,
    run: Sequence[tuple[ast.Assert, ast.Attribute]],
    declared: Mapping[str, ast.AnnAssign],
    fields: set[str],
) -> bool:
    imports = contracts.imports_for(model.unit)
    bases = model.declaration.bases
    return (
        len(bases) == 1
        and imports.resolved_qualified_name(bases[0]) in MODEL_BASES
        and all(_ordinary_model_member(statement, imports, fields) for statement in model.declaration.body)
        and all(_plain_comparison(contracts, model.unit, statement, declared[field.attr]) for statement, field in run)
    )


def _ordinary_model_member(statement: ast.stmt, imports: ImportIndex, fields: set[str]) -> bool:
    match statement:
        case (
            ast.FunctionDef(name=name, decorator_list=decorators)
            | ast.AsyncFunctionDef(name=name, decorator_list=decorators)
        ):
            return (
                not name.startswith("__")
                and name not in _DUMP_HOOKS
                and name not in fields
                and all(_ordinary_decorator(decorator, imports, fields) for decorator in decorators)
            )
        case (
            ast.Assign(targets=[ast.Name(id="model_config")], value=value)
            | ast.AnnAssign(target=ast.Name(id="model_config"), value=value)
        ):
            return _plain_config(value, imports)
        case ast.AnnAssign(target=ast.Name(id=name)):
            return name not in _DUMP_HOOKS and not name.startswith("__")
        case ast.Expr(value=ast.Constant(value=str())) | ast.Pass():
            return True
        case _:
            return False


def _ordinary_decorator(decorator: ast.expr, imports: ImportIndex, fields: AbstractSet[str]) -> bool:
    match decorator:
        case ast.Name(id="classmethod" | "property" | "staticmethod" as name):
            return imports.builtin_is_unshadowed(name)
        case ast.Call(func=factory, args=fields_validated) if fields_validated:
            return imports.resolved_qualified_name(factory) == "pydantic.field_validator" and all(
                isinstance(field, ast.Constant)
                and isinstance(field.value, str)
                and field.value != "*"
                and field.value not in fields
                for field in fields_validated
            )
        case _:
            return False


def _plain_config(value: ast.expr | None, imports: ImportIndex) -> bool:
    return (
        isinstance(value, ast.Call)
        and imports.resolved_qualified_name(value.func) == "pydantic.ConfigDict"
        and not value.args
        and all(
            keyword.arg in _CONFIG_OPTIONS and isinstance(keyword.value, ast.Constant) for keyword in value.keywords
        )
    )


def _plain_comparison(
    contracts: DeclaredContracts, unit: SourceUnit, statement: ast.Assert, field: ast.AnnAssign
) -> bool:
    match statement.test:
        case ast.Compare(ops=[ast.Eq()], comparators=[expected]):
            annotation = field.annotation
            if field.value is not None and not isinstance(field.value, ast.Constant):
                return False
            if (
                isinstance(annotation, ast.BinOp)
                and isinstance(annotation.op, ast.BitOr)
                and isinstance(annotation.right, ast.Constant)
                and annotation.right.value is None
            ):
                annotation = annotation.left
            carrier = _scalar_type(contracts, unit, annotation)
            return carrier is not None and carrier is _expected_type(contracts, expected)
        case _:
            return False


def _expected_type(contracts: DeclaredContracts, expected: ast.expr) -> _ScalarType | None:
    unit = contracts.unit
    if not isinstance(expected, ast.Name) or unit is None:
        return _constant_type(expected)
    provenance = contracts.context.static_resource_provenance
    if expected.id in provenance.mutated:
        return None
    match provenance.binding(expected.id, expected):
        case ast.arg(annotation=annotation) if annotation is not None:
            return _scalar_type(contracts, unit, annotation)
        case ast.Name() as binding:
            value = provenance.assignment_value(binding, expected)
            if (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and len(value.args) == 1
                and not value.keywords
            ):
                carrier = _new_type(contracts, unit, value.func)
                return carrier if carrier is _constant_type(value.args[0]) else None
            return _constant_type(value)
        case _:
            return None


def _constant_type(value: ast.expr | None) -> _ScalarType | None:
    match value:
        case ast.Constant(value=str()):
            return str
        case ast.Constant(value=int() as number) if not isinstance(number, bool):
            return int
        case _:
            return None


def _scalar_type(contracts: DeclaredContracts, unit: SourceUnit, annotation: ast.expr) -> _ScalarType | None:
    imports = contracts.imports_for(unit)
    if not isinstance(annotation, ast.Name):
        return None
    if annotation.id in _SCALAR_TYPES and imports.builtin_is_unshadowed(annotation.id):
        return _SCALAR_TYPES[annotation.id]
    return _new_type(contracts, unit, annotation)


def _new_type(contracts: DeclaredContracts, unit: SourceUnit, reference: ast.Name) -> _ScalarType | None:
    symbol = contracts.project.resolve(unit, reference)
    if symbol is None or (owner := contracts.project.source_unit(symbol.module)) is None or owner.tree is None:
        return None
    if (
        owner is not unit
        and contracts.imports_for(unit).resolved_qualified_name(reference) != f"{symbol.module}.{symbol.name}"
    ):
        return None
    imports = contracts.imports_for(owner)
    if symbol.name in module_rebindings(owner.tree):
        return None
    for statement in owner.tree.body:
        declaration = nominal_factory_call(statement)
        if declaration is None:
            continue
        target, factory, carrier = declaration
        if (
            target.id == symbol.name
            and imports.resolved_qualified_name(factory) in NEW_TYPE_ORIGINS
            and isinstance(carrier, ast.Name)
            and carrier.id in _SCALAR_TYPES
            and imports.builtin_is_unshadowed(carrier.id)
        ):
            return _SCALAR_TYPES[carrier.id]
    return None
