import ast
import math
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._annotation_semantics import module_rebindings
from sarj_python_lint.rules._ast_names import dotted_parts, enclosing_scope, root_name, terminal_name
from sarj_python_lint.rules._declared_contracts import (
    MODEL_BASES,
    SETTINGS_BASES,
    DeclaredContracts,
    written_attribute_roots,
)
from sarj_python_lint.rules._namespace_access import dynamic_namespace_access
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules._pydantic_field_contract import unique_members
from sarj_python_lint.rules._store_writes import own_nodes


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._declared_contracts import DeclaredClass
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._project_index import SourceUnit


_MAX_DEPTH = 8
_POSITIVE = frozenset({"PositiveFloat", "NonNegativeFloat"})
_NEGATIVE = frozenset({"NegativeFloat", "NonPositiveFloat"})
_CONFIGS = frozenset(
    {
        "pydantic.ConfigDict",
        "pydantic.config.ConfigDict",
        "pydantic_settings.SettingsConfigDict",
        "pydantic_settings.main.SettingsConfigDict",
    }
)
_PASSIVE_CONFIG = frozenset(
    {
        "arbitrary_types_allowed",
        "case_sensitive",
        "env_file",
        "env_file_encoding",
        "env_ignore_empty",
        "env_nested_delimiter",
        "env_prefix",
        "extra",
        "from_attributes",
        "frozen",
        "hide_input_in_errors",
        "populate_by_name",
        "str_strip_whitespace",
        "strict",
        "validate_assignment",
        "validate_by_alias",
        "validate_by_name",
        "validate_default",
    }
)
_FIELDS = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_UNITS = frozenset({"days", "seconds", "microseconds", "milliseconds", "minutes", "hours", "weeks"})
_PASSIVE_OPTIONS = frozenset(
    {
        "alias",
        "alias_priority",
        "default",
        "default_factory",
        "deprecated",
        "description",
        "examples",
        "exclude",
        "frozen",
        "init",
        "kw_only",
        "repr",
        "serialization_alias",
        "strict",
        "title",
        "validate_default",
        "validation_alias",
    }
)
_HEADER = "from datetime import timedelta\nfrom pydantic import BaseModel, Field, NonNegativeFloat\n\n"
_BODY = "\ndef interval(config: Config) -> timedelta:\n    return timedelta(seconds=config.delay)\n"


@final
class RequireFiniteTimedeltaInput(ProjectRule):
    id = "require-finite-timedelta-input"
    code = "SARJ792"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Reject infinity in signed Pydantic floats passed to timedelta.",
        rationale=(
            "Pydantic float fields admit infinity by default. A one-sided bound can still admit infinity, "
            "which raises OverflowError when datetime.timedelta converts it to an integer."
        ),
        remediation=(
            "Use FiniteFloat or add allow_inf_nan=False to the Pydantic field. Preserve any existing bounds and "
            "numeric wire format."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks direct field reads passed as positional arguments or duration keywords to import-proven "
                "datetime.timedelta. Resolves model parameters, nested fields and source-visible zero-argument "
                "settings factories with a declared model return and a matching constructor."
            ),
            (
                "Checks PositiveFloat, NonNegativeFloat, NegativeFloat, and NonPositiveFloat. Skips unresolved "
                "Field options, models with custom methods or configuration, and locally guarded or exception-handled "
                "conversions."
            ),
        ),
        examples={
            "infinite-shutdown-delay": RuleExample(
                title="A nonnegative setting admits positive infinity",
                outcome=ExampleOutcome.MATCH,
                files={"app/shutdown.py": _HEADER + "class Config(BaseModel):\n    delay: NonNegativeFloat\n" + _BODY},
                focus_path="app/shutdown.py",
                expected_count=1,
                public=True,
            ),
            "finite-shutdown-delay": RuleExample(
                title="The setting rejects infinity and keeps its nonnegative bound",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/shutdown.py": _HEADER
                    + "class Config(BaseModel):\n    delay: NonNegativeFloat = Field(allow_inf_nan=False)\n"
                    + _BODY,
                },
                focus_path="app/shutdown.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or "timedelta" not in context.symbol_source:
            return []
        candidates = _candidate_conversions(context)
        if not candidates:
            return []
        origins = AnnotationOrigins(context)
        if origins.provenance.wildcard:
            return []
        contracts = DeclaredContracts(context)
        return [
            Diagnostic(
                context.path,
                field.lineno,
                field.col_offset + 1,
                self.code,
                "This Pydantic float can be infinite and cause timedelta to raise OverflowError. Require a finite field.",
                severity=Severity.WARNING,
            )
            for call in candidates
            if origins.qualified(call.func, call) == "datetime.timedelta"
            for field in _duration_fields(call)
            if not context.suppressions.is_suppressed(field.lineno, self.code)
            and _unbounded_field(field, contracts, origins)
            and not _guarded(field, context)
        ]


def _candidate_conversions(context: PythonFileContext) -> list[ast.Call]:
    names = {"timedelta"}
    names.update(
        alias.asname
        for statement in context.nodes(ast.ImportFrom)
        if statement.level == 0 and statement.module == "datetime"
        for alias in statement.names
        if alias.name == "timedelta" and alias.asname is not None
    )
    return [call for call in context.nodes(ast.Call) if terminal_name(call.func) in names and _duration_fields(call)]


def _duration_fields(call: ast.Call) -> list[ast.Attribute]:
    arguments = [*call.args, *(item.value for item in call.keywords if item.arg in _UNITS)]
    return [item for item in arguments if isinstance(item, ast.Attribute)]


def _unbounded_field(field: ast.Attribute, contracts: DeclaredContracts, origins: AnnotationOrigins) -> bool:
    path = dotted_parts(field)
    if path is None or path[0] in origins.provenance.mutated | origins.provenance.external_bindings:
        return False
    model = _model_value(field.value, contracts, origins)
    if model is None or not _ordinary_pydantic_model(model, contracts):
        return False
    declaration = _unique_field(model, field.attr, contracts)
    return declaration is not None and _admits_infinity(declaration, contracts.imports_for(model.unit))


def _model_value(
    node: ast.expr, contracts: DeclaredContracts, origins: AnnotationOrigins, *, depth: int = 0
) -> DeclaredClass | None:
    if depth >= _MAX_DEPTH:
        return None
    match node:
        case ast.Name(id=name):
            match origins.binding(name, node):
                case ast.arg(annotation=ast.Name() | ast.Attribute()):
                    return contracts.value(node)
                case ast.Name() as binding if (value := origins.provenance.assignment_value(binding, node)) is not None:
                    return _model_value(value, contracts, origins, depth=depth + 1)
                case _:
                    return None
        case ast.Call(func=callee, args=[], keywords=[]):
            return _factory_model(callee, contracts, origins)
        case ast.Attribute(value=receiver, attr=name):
            owner = _model_value(receiver, contracts, origins, depth=depth + 1)
            if owner is not None and _ordinary_pydantic_model(owner, contracts):
                field = _unique_field(owner, name, contracts)
                if field is not None and isinstance(field.annotation, ast.Name | ast.Attribute):
                    return contracts.class_type(field.annotation, owner.unit)
        case _:
            pass
    return None


def _factory_model(callee: ast.expr, contracts: DeclaredContracts, origins: AnnotationOrigins) -> DeclaredClass | None:
    name = root_name(callee)
    if name is None or name in origins.provenance.mutated | origins.provenance.external_bindings:
        return None
    unit = contracts.unit
    if unit is None:
        return None
    binding = origins.binding(name, callee)
    parent = origins.context.parents.get(binding) if binding is not None else None
    if isinstance(parent, ast.Import | ast.ImportFrom) and isinstance(callee, ast.Name | ast.Attribute):
        symbol = ProjectIndexSet.imported_symbol(unit, callee, parent)
        if symbol is None or (source := contracts.project.source_unit(symbol.module)) is None:
            return None
        return _returned_model(source, symbol.name, contracts)
    if isinstance(binding, ast.FunctionDef) and isinstance(callee, ast.Name) and parent is unit.tree:
        return _returned_model(unit, name, contracts)
    return None


def _returned_model(unit: SourceUnit, name: str, contracts: DeclaredContracts) -> DeclaredClass | None:
    if unit.tree is None or name in module_rebindings(unit.tree):
        return None
    for member in unit.tree.body:
        match member:
            case ast.FunctionDef(
                name=member_name,
                returns=ast.Name() | ast.Attribute() as returns,
                decorator_list=[],
                body=[ast.Return(value=ast.Call(func=constructor, args=[], keywords=[]))],
            ) if member_name == name:
                model = contracts.class_type(returns, unit)
                if (
                    model is not None
                    and contracts.inherits(model, SETTINGS_BASES)
                    and model == contracts.class_type(constructor, unit)
                ):
                    return model
            case _:
                pass
    return None


def _unique_field(model: DeclaredClass, name: str, contracts: DeclaredContracts) -> ast.AnnAssign | None:
    return contracts.model_fields(model).get(name) if name in unique_members(model.declaration) else None


def _ordinary_pydantic_model(model: DeclaredClass, contracts: DeclaredContracts, *, depth: int = 0) -> bool:
    declaration = model.declaration
    if depth >= _MAX_DEPTH or len(declaration.bases) != 1 or declaration.keywords:
        return False
    tree = model.unit.tree
    if tree is None or declaration.name in written_attribute_roots(tree):
        return False
    imports = contracts.imports_for(model.unit)
    if not imports.bindings.keys().isdisjoint(written_attribute_roots(tree)) or not all(
        _passive_member(member, imports) for member in declaration.body
    ):
        return False
    base = declaration.bases[0]
    if imports.resolved_qualified_name(base) in MODEL_BASES | SETTINGS_BASES:
        return True
    parent = contracts.class_type(base, model.unit)
    return parent is not None and _ordinary_pydantic_model(parent, contracts, depth=depth + 1)


def _passive_member(member: ast.stmt, imports: ImportIndex) -> bool:
    match member:
        case ast.Pass() | ast.Expr(value=ast.Constant()):
            return True
        case (
            ast.AnnAssign(target=ast.Name(id="model_config"), value=value)
            | ast.Assign(targets=[ast.Name(id="model_config")], value=value)
        ):
            return _infinity_permitted_by_config(value, imports)
        case ast.AnnAssign(target=ast.Name()):
            return True
        case _:
            return False


def _infinity_permitted_by_config(value: ast.expr | None, imports: ImportIndex) -> bool:
    match value:
        case ast.Call(func=constructor, args=[], keywords=keywords) if (
            imports.resolved_qualified_name(constructor) in _CONFIGS
        ):
            return all(_infinity_config_option(item.arg, item.value) for item in keywords)
        case ast.Dict(keys=keys, values=values):
            return all(
                isinstance(key, ast.Constant)
                and isinstance(key.value, str)
                and _infinity_config_option(key.value, item)
                for key, item in zip(keys, values, strict=True)
            )
        case _:
            return False


def _infinity_config_option(name: str | None, value: ast.expr) -> bool:
    return name in _PASSIVE_CONFIG or (name == "allow_inf_nan" and _literal_true(value))


def _literal_true(value: ast.expr) -> bool:
    return isinstance(value, ast.Constant) and value.value is True


def _admits_infinity(field: ast.AnnAssign, imports: ImportIndex) -> bool:
    if (qualified := imports.resolved_qualified_name(field.annotation)) is None:
        return False
    module, _, alias = qualified.rpartition(".")
    if module not in {"pydantic", "pydantic.types"} or alias not in _POSITIVE | _NEGATIVE:
        return False
    value = field.value
    if value is None or _finite_literal(value):
        return True
    if not isinstance(value, ast.Call) or value.args or imports.resolved_qualified_name(value.func) not in _FIELDS:
        return False
    same_side = {"ge", "gt"} if alias in _POSITIVE else {"le", "lt"}
    return all(
        item.arg in _PASSIVE_OPTIONS
        or (item.arg in same_side and _finite_literal(item.value))
        or (item.arg == "allow_inf_nan" and _literal_true(item.value))
        for item in value.keywords
    )


def _finite_literal(value: ast.expr) -> bool:
    if isinstance(value, ast.UnaryOp) and isinstance(value.op, ast.UAdd | ast.USub):
        value = value.operand
    match value:
        case ast.Constant(value=int() | float() as number) if not isinstance(number, bool):
            try:
                return math.isfinite(number)
            except OverflowError:
                return False
        case _:
            return False


def _guarded(field: ast.Attribute, context: PythonFileContext) -> bool:
    scope = enclosing_scope(
        context.parents,
        field,
        (
            ast.FunctionDef,
            ast.AsyncFunctionDef,
            ast.Module,
            ast.Try,
            ast.TryStar,
            ast.IfExp,
            ast.Lambda,
            ast.ListComp,
            ast.SetComp,
            ast.DictComp,
            ast.GeneratorExp,
        ),
    )
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.Module) or (
        context.dynamic_namespace
        and context.tree is not None
        and any(
            dynamic_namespace_access(own_nodes(item), context.imports, context.parents)
            for item in (scope, context.tree)
        )
    ):
        return True
    return any(_tests_field(node, field) for node in own_nodes(scope))


def _tests_field(node: ast.AST, field: ast.Attribute) -> bool:
    match node:
        case ast.If(test=test) | ast.While(test=test) | ast.Assert(test=test) | ast.Match(subject=test):
            path = dotted_parts(field)
            return node.lineno <= field.lineno and any(
                isinstance(part, ast.Attribute) and dotted_parts(part) == path for part in ast.walk(test)
            )
        case _:
            return False
