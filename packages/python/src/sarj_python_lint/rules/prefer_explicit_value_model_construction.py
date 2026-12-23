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
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._declared_contracts import DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._namespace_access import dynamic_namespace_access
from sarj_python_lint.rules._value_models import declared_generic_value_model, value_model


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_HOOKS = frozenset({"__post_init__", "model_post_init", "__post_init_post_parse__"})


@final
class PreferExplicitValueModelConstruction(ProjectRule):
    id = "prefer-explicit-value-model-construction"
    code = "SARJ572"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Prefer declared validation and explicit factories over value-model initialization hooks.",
        rationale=(
            "Handwritten post-initialization hooks hide validation and normalization in a separate construction "
            "phase. Repeated scalar checks can diverge from field contracts, while implicit mutation and effects "
            "make a value model harder to construct and reason about."
        ),
        remediation=(
            "Express scalar constraints in Pydantic fields and keep cross-field validation in an explicit native "
            "validator. Use a named typed factory for deliberate construction work or side effects. Preserve "
            "strictness, immutability and cross-field invariants across construction paths. Pydantic "
            "model_construct runs model_post_init and bypasses validators."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports direct declarations of __post_init__, model_post_init and __post_init_post_parse__ in module-level import-proven stdlib/Pydantic dataclasses and Pydantic BaseModel subclasses. Direct dataclass decorators on generic classes resolve outside the type-parameter scope. A generic class can also inherit directly from an unshadowed native BaseModel. Source-visible stable Pydantic ancestry is followed with a bounded cycle guard.",
            "Class names, hook bodies and field names do not establish model identity. Unknown decorators, unsupported class-creation keywords, generic Pydantic ancestry beyond direct native bases, ambiguous or mutated native imports, wildcard imports, dynamic namespaces other than a method's own object.__setattr__(self, ...) writes, generated sources and unresolved ancestry are excluded. Dataclass identity inherited without a native decorator and nested classes are outside scope.",
            "Ordinary constructors, iteration and context-manager protocols, unrelated classes and free functions remain legal. Native field/model validators can express invariants on validated construction paths. Replacing initialization hooks requires reviewing the affected construction paths.",
        ),
        examples={
            "manual-dataclass-validation": RuleExample(
                title="Post-initialization repeats a field contract",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from dataclasses import dataclass\n"
                    "@dataclass(frozen=True, slots=True)\n"
                    "class AudioObject:\n"
                    "    generation: int\n"
                    "    def __post_init__(self) -> None:\n"
                    "        if type(self.generation) is not int or self.generation <= 0:\n"
                    "            raise ValueError('generation must be a positive integer')\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "declared-native-validation": RuleExample(
                title="The value field owns strict validation",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from typing import Annotated\n"
                    "from pydantic import BaseModel, ConfigDict, Field\n"
                    "class AudioObject(BaseModel):\n"
                    "    model_config = ConfigDict(frozen=True)\n"
                    "    generation: Annotated[int, Field(strict=True, gt=0)]\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
            "frozen-field-normalization": RuleExample(
                title="Post-initialization rewrites a frozen field",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from dataclasses import dataclass\n"
                    "@dataclass(frozen=True, slots=True)\n"
                    "class Agent:\n"
                    "    name: str\n"
                    "    def __post_init__(self) -> None:\n"
                    "        object.__setattr__(self, 'name', self.name.strip())\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=False,
            ),
            "pydantic-post-initialization": RuleExample(
                title="A native value model also keeps initialization explicit",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel\n"
                    "class AudioObject(BaseModel):\n"
                    "    generation: int\n"
                    "    def model_post_init(self, context: object) -> None:\n"
                    "        audit(self.generation)\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None or not any(hook in context.symbol_source for hook in _HOOKS):
            return []
        declarations = [
            (owner, hooks)
            for owner in context.tree.body
            if isinstance(owner, ast.ClassDef) and (hooks := _declared_hooks(owner))
        ]
        if not declarations or context.has_wildcard_import or _dynamic_namespace(context):
            return []
        contracts = DeclaredContracts(context)
        if contracts.unit is None:
            return []
        findings: list[Diagnostic] = []
        for owner, hooks in declarations:
            model = DeclaredClass(contracts.unit, owner)
            if not (declared_generic_value_model(model, contracts) or value_model(model, contracts)):
                continue
            findings.extend(
                Diagnostic(
                    context.path,
                    hook.lineno,
                    hook.col_offset + 1,
                    self.code,
                    f"Value-model hook `{hook.name}` hides a construction phase; use declared field constraints, "
                    "native validators or a named typed factory while preserving its invariants.",
                    severity=Severity.ERROR,
                )
                for hook in hooks
                if not context.suppressions.is_suppressed(hook.lineno, self.code)
            )
        return findings


def _declared_hooks(owner: ast.ClassDef) -> tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...]:
    return tuple(
        member
        for member in owner.body
        if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and member.name in _HOOKS
    )


def _dynamic_namespace(context: PythonFileContext) -> bool:
    if not context.dynamic_namespace:
        return False
    if any("object" in names for names in context.binding_inventory.bindings.values()):
        return True
    own_writes = {write for owner in context.nodes(ast.ClassDef) for write in _own_field_writes(owner)}
    return dynamic_namespace_access(
        (node for node in context.nodes(ast.AST) if node not in own_writes), context.imports, context.parents
    )


def _own_field_writes(owner: ast.ClassDef) -> Iterator[ast.expr]:
    for method in owner.body:
        if isinstance(method, ast.FunctionDef) and (receiver := _stable_receiver(method)) is not None:
            yield from (
                node.func for node in walk_ast(method) if isinstance(node, ast.Call) and _writes_field(node, receiver)
            )


def _stable_receiver(method: ast.FunctionDef) -> str | None:
    parameters = [*method.args.posonlyargs, *method.args.args]
    if not parameters or any(
        isinstance(node, ast.Name) and node.id == "staticmethod" for node in method.decorator_list
    ):
        return None
    receiver = parameters[0].arg
    return receiver if sum(receiver in binding_names(node) for node in walk_ast(method)) == 1 else None


def _writes_field(call: ast.Call, receiver: str) -> bool:
    match call:
        case ast.Call(
            func=ast.Attribute(value=ast.Name(id="object"), attr="__setattr__"), args=[ast.Name(id=target), *_]
        ):
            return target == receiver
        case _:
            return False
