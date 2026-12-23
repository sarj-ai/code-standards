from __future__ import annotations

import ast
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import SourceUnit


_MAX_DEPTH = 8


@final
class NoDictLiteralFromDict(ProjectRule):
    id = "no-dict-literal-from-dict"
    code = "SARJ633"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Construct typed objects directly instead of validating a field-by-field dict literal.",
        rationale="Passing a dict literal through from_dict hides the field names and value types from the type checker.",
        remediation="Call the typed constructor with named fields and use typed values for nested objects and enums.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "The rule matches call syntax and leaves the receiver class unresolved.",
            "It skips from_dict of a variable, of a call result, or of a dict containing a spread.",
            "model_validate is checked only for source-proven Pydantic BaseModel subclasses with an explicit or inherited native strict=True configuration (including annotated ClassVar model_config), known field-name keys and no call options. Coercing or unresolved models, alias-key boundaries, input-transforming validators or Json fields (including imported Annotated aliases), explicit try/except ValidationError boundaries, dynamic mapping .get() lookups, spread literals and context/strict overrides are excluded. This preserves intentional wire-data validation that motivated the original model_validate exclusion.",
            "When every value is an attribute of one object, consider model_validate(obj, from_attributes=True), retaining validation aliases for renamed fields. This is manual advice: constructor typing may require narrowing, and attribute validation can read defaults or trigger validators differently. No automatic fix is offered.",
            "**{...} and validate_python literals remain excluded.",
            "A model_validate dict is skipped when it feeds a value other than a call or constant to a field typed as a discriminated union (Field(discriminator=...) or Discriminator, directly or through an alias): the dict lets Pydantic pick the variant from its tag, which no constructor does.",
            "Test and test-support paths are skipped.",
        ),
        examples={
            "strict-model-dict": RuleExample(
                scenario="strict-model-construction",
                title="A strict model needlessly hides named fields in a dict",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/model.py": "from pydantic import BaseModel, ConfigDict\nclass Summary(BaseModel):\n    model_config = ConfigDict(strict=True)\n    duration: int\n\ndef summary(row):\n    return Summary.model_validate({'duration': row.total_duration})\n"
                },
                focus_path="app/model.py",
                expected_count=1,
                public=True,
            ),
            "strict-model-attributes": RuleExample(
                scenario="strict-model-construction",
                title="Attribute validation preserves a renamed field",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/model.py": "from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt\nclass Summary(BaseModel):\n    model_config = ConfigDict(strict=True)\n    duration: NonNegativeInt = Field(validation_alias='total_duration')\n\ndef summary(row):\n    return Summary.model_validate(row, from_attributes=True)\n"
                },
                focus_path="app/model.py",
                expected_count=0,
                public=True,
            ),
            "coercing-boundary": RuleExample(
                title="Wire values can intentionally need coercion",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/model.py": "from pydantic import BaseModel\nclass Payload(BaseModel):\n    value: int\nPayload.model_validate({'value': '12'})\n"
                },
                focus_path="app/model.py",
                expected_count=0,
                public=False,
            ),
            "dict-literal-through-from-dict": RuleExample(
                title="A dict literal hides the constructor fields from the type checker",
                outcome=ExampleOutcome.MATCH,
                files={"case.py": 'Body.from_dict({"name": name, "settings": {"type": "disable"}})\n'},
                focus_path="case.py",
                expected_count=1,
                public=True,
            ),
            "typed-constructor": RuleExample(
                title="The typed constructor exposes field names and value types",
                outcome=ExampleOutcome.NO_MATCH,
                files={"case.py": "Body(name=name, settings=Settings(type=SettingsType.DISABLE))\n"},
                focus_path="case.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not any(name in context.symbol_source for name in ("from_dict", "model_validate"))
            or context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        contracts = DeclaredContracts(context)
        findings: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            if context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            message = _construction_message(call, contracts, context)
            if message is not None:
                findings.append(
                    Diagnostic(
                        context.path, call.lineno, call.col_offset + 1, self.code, message, severity=Severity.ERROR
                    )
                )
        return findings


def _construction_message(call: ast.Call, contracts: DeclaredContracts, context: PythonFileContext) -> str | None:
    match call:
        case ast.Call(func=ast.Attribute(attr="model_validate")):
            return _model_message(call, contracts, context)
        case ast.Call(func=ast.Attribute(attr="from_dict"), args=[ast.Dict(keys=[_, *_] as keys)], keywords=[]) if all(
            isinstance(key, ast.Constant) and isinstance(key.value, str) for key in keys
        ):
            return "Build this object with its typed constructor; a dict literal passed through from_dict hides its keys and values from the type checker."
        case _:
            return None


def _model_message(call: ast.Call, contracts: DeclaredContracts, context: PythonFileContext) -> str | None:
    if (
        not isinstance(call.func, ast.Attribute)
        or call.keywords
        or len(call.args) != 1
        or _inside_validation_error_try(call, context)
    ):
        return None
    literal = call.args[0]
    if (
        not isinstance(literal, ast.Dict)
        or not literal.keys
        or not all(
            isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value.isidentifier()
            for key in literal.keys
        )
        or any(
            isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "get"
            for value in literal.values
        )
    ):
        return None
    model = contracts.class_type(call.func.value)
    if model is None or not contracts.inherits(model, MODEL_BASES) or not _strict_model(model, contracts):
        return None
    fields = contracts.model_fields(model, inherited=True)
    if (
        any(not isinstance(key, ast.Constant) or key.value not in fields for key in literal.keys)
        or _input_boundary(model, contracts)
        or _dispatches_variant(literal, fields, model, contracts)
    ):
        return None
    message = "Construct this strict Pydantic model with named keyword fields instead of passing a dict literal to model_validate."
    sources = {ast.dump(value.value): value.value for value in literal.values if isinstance(value, ast.Attribute)}
    if len(sources) == 1 and all(isinstance(value, ast.Attribute) for value in literal.values):
        source = ast.unparse(next(iter(sources.values())))
        message += (
            f" Or use model_validate({source}, from_attributes=True), retaining validation aliases for renamed fields."
        )
    return message


def _strict_model(model: DeclaredClass, contracts: DeclaredContracts) -> bool:
    return _resolved_strictness(model, contracts, frozenset()) is True


def _resolved_strictness(
    model: DeclaredClass, contracts: DeclaredContracts, seen: frozenset[ast.ClassDef]
) -> bool | None:
    if model.declaration in seen or len(seen) >= _MAX_DEPTH:
        return False
    if any(
        isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef) and statement.name == "model_validate"
        for statement in model.declaration.body
    ):
        return False
    if (own_strict := _own_model_strictness(model, contracts)) is not None:
        return own_strict
    next_seen = seen | {model.declaration}
    for base in model.declaration.bases:
        if (parent := contracts.class_type(base, model.unit)) is None:
            continue
        if (parent_strict := _resolved_strictness(parent, contracts, next_seen)) is not None:
            return parent_strict
    return None


def _own_model_strictness(model: DeclaredClass, contracts: DeclaredContracts) -> bool | None:
    configs: list[ast.expr] = []
    for statement in model.declaration.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id="model_config")], value=config):
                configs.append(config)
            case ast.AnnAssign(target=ast.Name(id="model_config"), value=config) if config is not None:
                configs.append(config)
            case _:
                continue
    if not configs:
        return None
    return _strict_config(configs[-1], model, contracts)


def _strict_config(config: ast.expr, model: DeclaredClass, contracts: DeclaredContracts) -> bool | None:
    match config:
        case ast.Call() if contracts.imports_for(model.unit).resolves(
            config.func, sources=frozenset({"pydantic", "pydantic.config"}), symbol="ConfigDict"
        ):
            if config.args or any(keyword.arg is None for keyword in config.keywords):
                return False
            for keyword in reversed(config.keywords):
                if keyword.arg == "strict":
                    return isinstance(keyword.value, ast.Constant) and keyword.value.value is True
            return None
        case ast.Dict() if all(isinstance(key, ast.Constant) and isinstance(key.value, str) for key in config.keys):
            return _dict_strictness(config)
        case _:
            return False


def _dict_strictness(config: ast.Dict) -> bool | None:
    for key, value in zip(reversed(config.keys), reversed(config.values), strict=True):
        if isinstance(key, ast.Constant) and key.value == "strict":
            return isinstance(value, ast.Constant) and value.value is True
    return None


def _method_transforms_input(
    method: ast.FunctionDef | ast.AsyncFunctionDef, model: DeclaredClass, contracts: DeclaredContracts
) -> bool:
    if method.name in {"model_validate", "__init__"}:
        return True
    imports = contracts.imports_for(model.unit)
    return any(
        isinstance(decorator, ast.Call)
        and imports.resolved_symbol(decorator.func, sources=frozenset({"pydantic", "pydantic.functional_validators"}))
        in {"field_validator", "model_validator"}
        for decorator in method.decorator_list
    )


def _input_boundary(
    model: DeclaredClass, contracts: DeclaredContracts, seen: frozenset[ast.ClassDef] = frozenset()
) -> bool:
    if model.declaration in seen or len(seen) >= _MAX_DEPTH:
        return True
    for statement in model.declaration.body:
        match statement:
            case ast.FunctionDef() | ast.AsyncFunctionDef() if _method_transforms_input(statement, model, contracts):
                return True
            case ast.AnnAssign() if _input_transform(statement.annotation, model.unit, contracts) or (
                statement.value is not None and _input_transform(statement.value, model.unit, contracts)
            ):
                return True
            case _:
                continue
    return any(
        _input_boundary(parent, contracts, seen | {model.declaration})
        for base in model.declaration.bases
        if (parent := contracts.class_type(base, model.unit)) is not None
    )


def _inside_validation_error_try(call: ast.Call, context: PythonFileContext) -> bool:
    node: ast.AST = call
    while (parent := context.parents.get(node)) is not None:
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            return False
        if (
            isinstance(parent, ast.Try | ast.TryStar)
            and any(node is stmt for stmt in parent.body)
            and any(_handles_validation_error(handler.type, context) for handler in parent.handlers)
        ):
            return True
        node = parent
    return False


def _handles_validation_error(handled: ast.expr | None, context: PythonFileContext) -> bool:
    if handled is None:
        return False
    types = handled.elts if isinstance(handled, ast.Tuple) else [handled]
    return any(
        context.imports.resolves(
            item,
            sources=frozenset({"pydantic", "pydantic_core", "pydantic.errors"}),
            symbol="ValidationError",
        )
        for item in types
    )


def _dispatches_variant(
    literal: ast.Dict, fields: Mapping[str, ast.AnnAssign], model: DeclaredClass, contracts: DeclaredContracts
) -> bool:
    return any(
        isinstance(key, ast.Constant)
        and isinstance(key.value, str)
        and not isinstance(value, ast.Call | ast.Constant)
        and _discriminated(fields[key.value].annotation, model.unit, contracts)
        for key, value in zip(literal.keys, literal.values, strict=True)
    )


def _discriminated(annotation: ast.expr, unit: SourceUnit, contracts: DeclaredContracts, depth: int = 0) -> bool:
    if depth >= _MAX_DEPTH:
        return False
    imports = contracts.imports_for(unit)
    for node in walk_ast(annotation):
        if isinstance(node, ast.Call):
            name = imports.resolved_symbol(
                node.func, sources=frozenset({"pydantic", "pydantic.fields", "pydantic.types"})
            )
            if name == "Discriminator" or (
                name == "Field" and any(keyword.arg == "discriminator" for keyword in node.keywords)
            ):
                return True
        if (
            isinstance(node, ast.Name | ast.Attribute)
            and (alias := contracts.alias_value(node, unit)) is not None
            and _discriminated(alias.expression, alias.unit, contracts, depth + 1)
        ):
            return True
    return False


def _input_transform(annotation: ast.expr, unit: SourceUnit, contracts: DeclaredContracts, depth: int = 0) -> bool:
    if depth >= _MAX_DEPTH:
        return True
    imports = contracts.imports_for(unit)
    for node in walk_ast(annotation):
        if isinstance(node, ast.Subscript) and imports.resolves(
            node.value, sources=frozenset({"pydantic", "pydantic.types"}), symbol="Json"
        ):
            return True
        if isinstance(node, ast.Call):
            name = imports.resolved_symbol(
                node.func, sources=frozenset({"pydantic", "pydantic.functional_validators", "pydantic.fields"})
            )
            if name in {"BeforeValidator", "PlainValidator", "WrapValidator"} or (
                name == "Field"
                and any(
                    keyword.arg == "strict" and isinstance(keyword.value, ast.Constant) and keyword.value.value is False
                    for keyword in node.keywords
                )
            ):
                return True
        if (
            isinstance(node, ast.Name | ast.Attribute)
            and (alias := contracts.alias_value(node, unit)) is not None
            and _input_transform(alias.expression, alias.unit, contracts, depth + 1)
        ):
            return True
    return False
