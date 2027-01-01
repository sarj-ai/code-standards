from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, final, override
from weakref import WeakKeyDictionary

from sarj_python_lint._secret_names import is_secret_name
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
)
from sarj_python_lint.rules._alias_structures import AliasDefinition, project_aliases, structure
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES, DeclaredContracts
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_support_path
from sarj_python_lint.rules._scalar_aliases import scalar_members
from sarj_python_lint.rules._scalar_rewrites import (
    ConstraintRewrite,
    constraint_fix,
    has_no_other_default,
    plain_field_default,
    touches_a_comment,
)


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._first_party import FirstPartyFacts
    from sarj_python_lint.rules._nominal_project import NominalScope
    from sarj_python_lint.rules._project_index import ProjectIndexSet


_CONSTRAINT_PROVIDERS = frozenset(
    {"pydantic.Field", "pydantic.fields.Field", "pydantic.StringConstraints", "pydantic.types.StringConstraints"}
)
_FIELD_METADATA = frozenset(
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
        "json_schema_extra",
        "repr",
        "serialization_alias",
        "title",
        "validation_alias",
    }
)
_TYPE_NAMES: WeakKeyDictionary[ProjectIndexSet, frozenset[str]] = WeakKeyDictionary()
_VALIDATORS = frozenset({"pydantic.field_validator", "pydantic.functional_validators.field_validator"})
_REFERENCE = ast.parse(
    "from typing import Annotated\nimport pydantic\n"
    "Annotated[str, pydantic.StringConstraints(min_length=1)]\nAnnotated[str, pydantic.Field(min_length=1)]\n"
)
_REFERENCE_IMPORTS = ImportIndex.from_tree(_REFERENCE, module_scope_only=True)
_SHARED_STRUCTURES = frozenset(
    structure(statement.value, _REFERENCE_IMPORTS) for statement in _REFERENCE.body if isinstance(statement, ast.Expr)
)
_DECLARE = "Declare one shared `NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]` alias and annotate with it instead of repeating min_length=1."
_BAD = "from pydantic import BaseModel, Field\nclass Message(BaseModel):\n    phrase: str = Field(min_length=1)\n"
_LOCAL = (
    "from typing import Annotated\nfrom pydantic import BaseModel, Field, StringConstraints\n"
    "NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\nclass Message(BaseModel):\n"
)
_LOCAL_BAD = _LOCAL + "    phrase: str = Field(min_length=1, description='Spoken text')\n"
_LOCAL_FIXED = _LOCAL + "    phrase: NonEmptyStr = Field(description='Spoken text')\n"
_GOOD = (
    "from typing import Annotated\nfrom pydantic import BaseModel, StringConstraints\n"
    "NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n"
    "class Message(BaseModel):\n    phrase: NonEmptyStr\n"
)


@final
class PreferSharedNonemptyStr(ProjectRule):
    id = "prefer-shared-nonempty-str"
    code = "SARJ645"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use the shared non-empty string alias instead of a one-off min_length=1 constraint.",
        rationale="A non-empty string spelled as a one-off min_length=1 is the same domain written many ways. Copies drift (some later add a blank check, some do not) and readers cannot tell which fields share the rule.",
        remediation="Annotate with the project's shared NonEmptyStr alias. Where blank text must also be rejected, use a shared NonBlankStr alias that adds pattern=r'\\S' instead of stripping in a validator.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Checks source-proven Pydantic model and settings fields annotated str (Optional and Annotated included) whose only string constraint is min_length=1, given by Field or StringConstraints in the annotation or the default. Field metadata such as default, alias and description is allowed beside it.",
            "Fields with another string constraint (max_length, pattern, strip_whitespace, strict), other Annotated metadata such as a BeforeValidator, a named alias annotation, or a field_validator for the same field are left alone, since they need a different alias or already check blank text. Identifier names (an id token), credential names that prefer-secret-field-type reports (token, secret, password), and names that match a project type alias or NewType in snake case (phone_number for PhoneNumber) are left to the nominal-type rules.",
            "The shared alias is found by structure, not by name: the message names a public module-level alias equal to Annotated[str, StringConstraints(min_length=1)] or Annotated[str, Field(min_length=1)] that the reporting file may import, from its own distribution or one it declares as a dependency, preferring a dependency. Aliases in scripts, tests, test support or __main__ modules are never named; with none eligible, the message asks to declare one.",
            "Function parameters and module-level aliases are not checked; duplicate alias definitions are no-duplicate-type-alias's concern.",
            "The safe autofix annotates with the named alias and removes only min_length=1, which keeps validation and the JSON schema. It is offered only when the module already binds that alias: imported from its defining module, or defined earlier in the same module. Otherwise the finding has no fix. Annotated[str | None, Field(min_length=1)] with no other metadata has none either, nor has a field with a comment inside the changed text or a name that the class could inherit. An alias declared with a type statement also has none, because Pydantic writes it to $defs and so changes the JSON schema.",
        ),
        examples={
            "one-off-min-length": RuleExample(
                title="A field repeats min_length=1",
                outcome=ExampleOutcome.MATCH,
                files={"app/models.py": _BAD},
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "bound-shared-alias": RuleExample(
                scenario="bound-shared-alias",
                title="A field repeats min_length=1 although the module binds the shared alias",
                outcome=ExampleOutcome.MATCH,
                files={"app/models.py": _LOCAL_BAD},
                focus_path="app/models.py",
                expected_count=1,
                public=True,
                fixed_files={"app/models.py": _LOCAL_FIXED},
            ),
            "bound-shared-alias-used": RuleExample(
                scenario="bound-shared-alias",
                title="The field uses the bound shared alias",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/models.py": _LOCAL_FIXED},
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
            "shared-nonempty-alias": RuleExample(
                title="The field uses the shared alias",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/models.py": _GOOD},
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or "min_length" not in context.source:
            return []
        contracts = DeclaredContracts(context)
        facts = AnnotationOrigins(context)
        alias: AliasDefinition | None = None
        findings: list[Diagnostic] = []
        for model in context.tree.body:
            if not isinstance(model, ast.ClassDef):
                continue
            resolved = contracts.class_type(ast.Name(id=model.name))
            if resolved is None or not contracts.inherits(resolved, MODEL_BASES | SETTINGS_BASES):
                continue
            validated = _validated_fields(model, facts)
            if "*" in validated:
                continue
            for name, field in contracts.model_fields(resolved).items():
                if (
                    name in validated
                    or _named_elsewhere(name, contracts.project)
                    or (rewrite := _lone_min_length(field, facts, contracts)) is None
                    or context.suppressions.is_suppressed(field.lineno, self.code)
                ):
                    continue
                if not findings:
                    alias = _shared_alias(context, contracts.project)
                findings.append(
                    Diagnostic(
                        context.path,
                        field.lineno,
                        field.col_offset + 1,
                        self.code,
                        _message(alias),
                        severity=Severity.ERROR,
                        fixes=_alias_fix(alias, rewrite, field, facts),
                    )
                )
        return findings


def _lone_min_length(
    field: ast.AnnAssign, facts: AnnotationOrigins, contracts: DeclaredContracts
) -> ConstraintRewrite | None:
    members = scalar_members(field.annotation, contracts.unit, contracts.project)
    if len(members) != 1 or (member := members[0]) is None or member.primitive != "str" or member.alias is not None:
        return None
    if any(not _constraint_call(item.expression, facts, field) for item in member.metadata):
        return None
    if not facts.builtin(member.node, "str", field.annotation):
        return None
    constraints = [
        (keyword, call)
        for call in _constraint_calls(field, facts)
        for keyword in call.keywords
        if keyword.arg not in _FIELD_METADATA
    ]
    match constraints:
        case [(ast.keyword(arg="min_length", value=ast.Constant(value=int() as raw)) as keyword, call)] if (
            not isinstance(raw, bool) and raw == 1
        ):
            return ConstraintRewrite(member.node, keyword, call)
        case _:
            return None


def _constraint_call(item: ast.expr, facts: AnnotationOrigins, field: ast.AnnAssign) -> bool:
    return isinstance(item, ast.Call) and facts.qualified(item.func, field) in _CONSTRAINT_PROVIDERS


def _named_elsewhere(name: str, project: ProjectIndexSet) -> bool:
    tokens = name.lower().split("_")
    return "id" in tokens or "ids" in tokens or is_secret_name(name) or name.lower() in _type_names(project)


def _type_names(project: ProjectIndexSet) -> frozenset[str]:
    cached = _TYPE_NAMES.get(project)
    if cached is None:
        cached = frozenset(
            _snake_case(item.name.lstrip("_")) for group in project_aliases(project).values() for item in group
        )
        _TYPE_NAMES[project] = cached
    return cached


def _snake_case(name: str) -> str:
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)).lower()


def _constraint_calls(field: ast.AnnAssign, facts: AnnotationOrigins) -> Iterator[ast.Call]:
    candidates = [*walk_ast(field.annotation)]
    if isinstance(field.value, ast.Call):
        candidates.append(field.value)
    for node in candidates:
        if isinstance(node, ast.Call) and facts.qualified(node.func, field) in _CONSTRAINT_PROVIDERS:
            yield node


def _validated_fields(model: ast.ClassDef, facts: AnnotationOrigins) -> frozenset[str]:
    decorators = [
        decorator
        for method in model.body
        if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
        for decorator in method.decorator_list
        if isinstance(decorator, ast.Call) and facts.qualified(decorator.func, decorator) in _VALIDATORS
    ]
    return frozenset(
        argument.value
        for decorator in decorators
        for argument in decorator.args
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
    )


def _shared_alias(context: PythonFileContext, project: ProjectIndexSet) -> AliasDefinition | None:
    facts = context.session.first_party
    scope = context.session.nominal_project.scope(context.path, facts, project=context.session.project)
    own = distribution_root(context.path, facts=facts)
    definitions = project_aliases(project)
    shared = sorted(
        (
            item
            for key in _SHARED_STRUCTURES
            for item in definitions.get(key, ())
            if not item.name.startswith("_") and _importable(item, context.path, own, scope, facts)
        ),
        key=lambda item: (distribution_root(item.path, facts=facts) == own, item.module, item.name),
    )
    return shared[0] if shared else None


def _importable(
    alias: AliasDefinition, path: Path, own: Path | None, scope: NominalScope, facts: FirstPartyFacts
) -> bool:
    if alias.path == path:
        return True
    if is_test_support_path(alias.path) or "scripts" in alias.path.parts or alias.path.name == "__main__.py":
        return False
    if own is not None and distribution_root(alias.path, facts=facts) == own:
        return True
    source = scope.get(alias.module)
    return source is not None and source.path == alias.path.resolve()


def _message(alias: AliasDefinition | None) -> str:
    if alias is None:
        return _DECLARE
    return f"Annotate with the shared `{alias.name}` from `{alias.module}` instead of repeating min_length=1."


def _alias_fix(
    alias: AliasDefinition | None, rewrite: ConstraintRewrite, field: ast.AnnAssign, facts: AnnotationOrigins
) -> tuple[Fix, ...]:
    if (
        alias is None
        or isinstance(alias.node, ast.TypeAlias)
        or (bound_name := _bound_alias_name(alias, field, facts)) is None
    ):
        return ()
    call = rewrite.call
    if (
        field.value is call
        and len(call.keywords) == 1
        and not call.args
        and not (
            plain_field_default(field.annotation, call, facts.context.source_lines)
            and has_no_other_default(field, facts)
        )
    ):
        return ()
    fixes = constraint_fix(rewrite, bound_name, field, facts.context, f"Use {bound_name}")
    joins_lines = any(edit.start_line < edit.end_line for fix in fixes for edit in fix.edits)
    return () if joins_lines and touches_a_comment(fixes, field, facts.context) else fixes


def _bound_alias_name(alias: AliasDefinition, field: ast.AnnAssign, facts: AnnotationOrigins) -> str | None:
    if alias.path == facts.context.path and alias.node.lineno < field.lineno:
        return alias.name
    target = f"{alias.module}.{alias.name}"
    if facts.qualified(ast.Name(id=alias.name), field) == target:
        return alias.name
    return next(
        (
            name
            for name in sorted(facts.context.module_imports.bindings)
            if facts.qualified(ast.Name(id=name), field) == target
        ),
        None,
    )
