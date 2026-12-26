from __future__ import annotations

import ast
from dataclasses import dataclass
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
from sarj_python_lint.rules._annotation_semantics import module_rebindings
from sarj_python_lint.rules._ast_names import dotted_parts, terminal_name
from sarj_python_lint.rules._declared_contracts import (
    MODEL_BASES,
    SETTINGS_BASES,
    DeclaredAnnotation,
    DeclaredClass,
    DeclaredContracts,
)
from sarj_python_lint.rules._model_scope import (
    field_default,
    field_statements,
    is_none,
    parse_annotation,
    pydantic_models,
    unwrap_annotation,
)
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import SymbolRef


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import SourceUnit


_ENUM_BASES: Final = frozenset({"Enum", "StrEnum", "IntEnum", "Flag", "IntFlag", "ReprEnum"})
_ENUM_SOURCES: Final = frozenset({"enum"})
_ENUM_QUALIFIED_BASES: Final = frozenset(f"enum.{base}" for base in _ENUM_BASES)
_DATACLASS_DECORATORS: Final = frozenset({"dataclasses.dataclass", "pydantic.dataclasses.dataclass"})
_PYDANTIC_BASES: Final = (
    MODEL_BASES | SETTINGS_BASES | frozenset({"pydantic.RootModel", "pydantic.root_model.RootModel"})
)
_MAX_RESOLUTION_DEPTH: Final = 8
_FIELD_NAME: Final = re.compile(r"^(?:status|state)$")
_TYPE_NAME: Final = re.compile(r"Status$")
_PARTIAL_MODEL: Final = re.compile(
    r"Update|Patch|Filter|Query|Search|Params|Args|Input|Upsert|Create|Override|Evidence|Failure|Issue|Assertion|Observation|Outcome"
)
_MESSAGE = (
    "Field `{name}` holds a status enum but is optional or defaults to None, so 'no status' is a hidden extra state. "
    "Add an explicit member such as UNKNOWN or PENDING, or make the field required."
)
_BAD = (
    "from enum import StrEnum\n"
    "from pydantic import BaseModel\n"
    "class JobStatus(StrEnum):\n"
    "    ACTIVE = 'active'\n"
    "    ENDED = 'ended'\n"
    "class Job(BaseModel):\n"
    "    status: JobStatus | None = None\n"
)
_GOOD = (
    "from enum import StrEnum\n"
    "from pydantic import BaseModel\n"
    "class JobStatus(StrEnum):\n"
    "    PENDING = 'pending'\n"
    "    ACTIVE = 'active'\n"
    "    ENDED = 'ended'\n"
    "class Job(BaseModel):\n"
    "    status: JobStatus = JobStatus.PENDING\n"
)


class _FileState(NamedTuple):
    contracts: DeclaredContracts
    unit: SourceUnit
    local_enums: frozenset[str]
    local_names: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ResolvedAnnotation:
    core: ast.expr
    unit: SourceUnit
    optional: bool


@dataclass(frozen=True, slots=True)
class _AliasKey:
    path: Path
    name: str


@dataclass(frozen=True, slots=True)
class _SymbolResolution:
    resolved_class: DeclaredClass | None
    in_project: bool = False


@final
class NoOptionalStatusEnumField(ProjectRule):
    id = "no-optional-status-enum-field"
    code = "SARJ682"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="A status or state field typed as an enum must not be optional or default to None.",
        rationale=(
            "None next to a closed set of statuses is an undeclared extra state that every consumer must remember to "
            "handle, and a missing status cannot be told apart from a status that was never loaded."
        ),
        remediation=(
            "Make the field required, or give it a default member and model the starting state explicitly, for "
            "example PENDING or UNKNOWN."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Fields are annotated public attributes of Pydantic models and settings (including subclasses of "
                "imported project `BaseModel`/`BaseSettings` classes), standard-library and Pydantic dataclasses, "
                "and `NamedTuple` records whose name is exactly `status` or `state`; prefixed names such as "
                "`task_status` are not inspected."
            ),
            (
                "Classes whose name contains Update, Patch, Filter, Query, Search, Params, Args, Input, Upsert, "
                "Create or Override, or the word List as a whole CamelCase word (`PlaylistItem` is inspected), are skipped, since None there means 'leave unchanged' or 'any status'; so are "
                "Evidence, Failure, Issue, Assertion, Observation and Outcome records, where None means 'not observed'."
            ),
            (
                "The type must be an enum: a same-file or same-project `enum` subclass (resolved across project "
                "modules and local or same-project type aliases), or an unresolved external imported name ending in "
                "`Status`; unresolved external `*State` names are not guessed to be enums, and same-project non-enum "
                "definitions (including non-enum classes, `NewType`, or `dict`/`Literal` aliases, even when named "
                "`*Status`) are not enums. A field is reported when it is optional (`X | None`, `Optional[X]`) or "
                "defaults to None."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "optional-status-enum": RuleExample(
                title="An optional status enum adds a hidden state",
                outcome=ExampleOutcome.MATCH,
                files={"app/models.py": _BAD},
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "explicit-initial-status": RuleExample(
                title="The initial state is an explicit member",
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
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        contracts = DeclaredContracts(context)
        if contracts.unit is None:
            return []
        state = _FileState(contracts, contracts.unit, _local_enums(context), _local_names(context.tree))
        findings: list[Diagnostic] = []
        for field in _fields(context, contracts, contracts.unit):
            name = ast.unparse(field.target)
            if not _FIELD_NAME.match(name) or not _optional_enum(field, state):
                continue
            if context.suppressions.is_suppressed(field.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    field.lineno,
                    field.col_offset + 1,
                    self.code,
                    _MESSAGE.format(name=name),
                    severity=Severity.ERROR,
                )
            )
        return sorted(findings, key=lambda item: item.line)


def _fields(context: PythonFileContext, contracts: DeclaredContracts, unit: SourceUnit) -> Iterator[ast.AnnAssign]:
    models = pydantic_models(context)
    classes = [model.node for model in models.values()]
    classes.extend(
        node
        for node in context.nodes(ast.ClassDef)
        if node.name not in models
        and (
            any(context.module_imports.resolved_qualified_name(base) == "typing.NamedTuple" for base in node.bases)
            or any(
                context.module_imports.resolved_qualified_name(
                    decorator.func if isinstance(decorator, ast.Call) else decorator
                )
                in _DATACLASS_DECORATORS
                for decorator in node.decorator_list
            )
            or _is_project_pydantic_subclass(node, context, contracts, unit)
        )
    )
    for cls in classes:
        if not _PARTIAL_MODEL.search(cls.name) and "List" not in _name_words(cls.name):
            yield from field_statements(cls)


def _is_project_pydantic_subclass(
    node: ast.ClassDef, context: PythonFileContext, contracts: DeclaredContracts, unit: SourceUnit
) -> bool:
    if context.parents.get(node) is not context.tree:
        return False
    for written_base in node.bases:
        base = written_base.value if isinstance(written_base, ast.Subscript) else written_base
        resolved = _resolve_project_symbol(contracts, base, unit).resolved_class
        if resolved is not None and _inherits_from(contracts, resolved, _PYDANTIC_BASES):
            return True
    return False


def _name_words(name: str) -> list[str]:
    return re.findall(r"[A-Z][a-z0-9]*|[a-z0-9]+", name)


def _local_enums(context: PythonFileContext) -> frozenset[str]:
    tree = context.tree
    if tree is None:
        return frozenset()
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    names: set[str] = set()
    changed = True
    while changed:
        changed = False
        for node in classes:
            if node.name in names:
                continue
            if any(
                (isinstance(base, ast.Name) and base.id in names)
                or context.module_imports.resolved_symbol(base, sources=_ENUM_SOURCES) in _ENUM_BASES
                for base in node.bases
            ):
                names.add(node.name)
                changed = True
    return frozenset(names)


def _optional_enum(field: ast.AnnAssign, state: _FileState) -> bool:
    if (resolved := _unwrap_with_aliases(state.contracts, state.unit, field.annotation)) is None:
        return False
    default = field_default(field.value)
    if not (resolved.optional or (default is not None and is_none(default))):
        return False
    return _is_enum_type(resolved.core, resolved.unit, state)


def _unwrap_with_aliases(
    contracts: DeclaredContracts, start_unit: SourceUnit, annotation: ast.expr
) -> _ResolvedAnnotation | None:
    node = parse_annotation(annotation)
    unit = start_unit
    optional = False
    seen: set[_AliasKey] = set()
    for _ in range(_MAX_RESOLUTION_DEPTH + 1):
        if node is None:
            return None
        unwrapped = unwrap_annotation(node)
        optional = optional or unwrapped.optional
        if unwrapped.core is None:
            return None
        core = unwrapped.core
        if (alias := _resolve_alias(contracts, core, unit)) is None:
            return _ResolvedAnnotation(core, unit, optional)
        key = _AliasKey(unit.path, ast.unparse(core))
        if key in seen:
            return None
        seen.add(key)
        unit = alias.unit
        node = parse_annotation(alias.expression)
    return None


def _resolve_alias(contracts: DeclaredContracts, core: ast.expr, unit: SourceUnit) -> DeclaredAnnotation | None:
    if (declared := contracts.alias_value(core, unit)) is not None and not (
        isinstance(core, ast.Name) and core.id in _local_names(unit.tree) and declared.unit.path != unit.path
    ):
        return declared
    if (simple := _simple_name_alias(unit, core)) is not None:
        return DeclaredAnnotation(unit, simple)
    return None


def _simple_name_alias(unit: SourceUnit, core: ast.expr) -> ast.expr | None:
    if unit.tree is None or not isinstance(core, ast.Name) or core.id in module_rebindings(unit.tree):
        return None
    for statement in unit.tree.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=bound)], value=ast.Name() | ast.Attribute() as value) if (
                bound == core.id
            ):
                return value
            case _:
                pass
    return None


def _is_enum_type(core: ast.expr, core_unit: SourceUnit, state: _FileState) -> bool:
    if (name := terminal_name(core)) is None:
        return False
    contracts = state.contracts
    if core_unit is state.unit and isinstance(core, ast.Name) and name in state.local_enums:
        return True
    unit_local_names = state.local_names if core_unit is state.unit else _local_names(core_unit.tree)
    resolution = _resolve_project_symbol(contracts, core, core_unit, local_names=unit_local_names)
    if resolution.resolved_class is not None:
        return _inherits_from(contracts, resolution.resolved_class, _ENUM_QUALIFIED_BASES)
    if resolution.in_project:
        return False
    imports = contracts.context.module_imports if core_unit is state.unit else contracts.imports_for(core_unit)
    resolved = imports.resolved_qualified_name(core)
    imported_symbol = resolved.rsplit(".", 1)[-1] if resolved is not None else name
    return bool(_TYPE_NAME.search(imported_symbol))


def _resolve_project_symbol(
    contracts: DeclaredContracts,
    expression: ast.expr,
    unit: SourceUnit,
    *,
    local_names: frozenset[str] | None = None,
) -> _SymbolResolution:
    names = _local_names(unit.tree) if local_names is None else local_names
    match expression:
        case ast.Name():
            if expression.id in names:
                if (declaration := _local_class(unit, expression.id)) is not None:
                    return _SymbolResolution(DeclaredClass(unit, declaration), in_project=True)
                return _SymbolResolution(None, in_project=True)
            if (imported := unit.imports.get(expression.id)) is not None:
                if not imported.name:
                    return _SymbolResolution(
                        None, in_project=contracts.project.source_unit(imported.module) is not None
                    )
                return _resolve_symbol_to_class(contracts, imported)
            if unit.module is not None:
                return _resolve_symbol_to_class(contracts, SymbolRef(unit.module, expression.id))
            return _SymbolResolution(None, in_project=False)
        case ast.Attribute():
            return _resolve_attribute_symbol(contracts, expression, unit, names)
        case _:
            return _SymbolResolution(None, in_project=False)


def _resolve_attribute_symbol(
    contracts: DeclaredContracts,
    expression: ast.Attribute,
    unit: SourceUnit,
    local_names: frozenset[str],
) -> _SymbolResolution:
    if (parts := dotted_parts(expression)) is None:
        return _SymbolResolution(None, in_project=False)
    if parts[0] in local_names:
        return _SymbolResolution(None, in_project=True)
    if (root := unit.imports.get(parts[0])) is None:
        return _SymbolResolution(None, in_project=False)
    segments = (
        *(root.module.split(".") if root.module else ()),
        *((root.name,) if root.name else ()),
        *parts[1:],
    )
    full_module = ".".join(segments[:-1])
    if not full_module:
        return _SymbolResolution(None, in_project=False)
    if contracts.project.source_unit(full_module) is not None:
        return _resolve_symbol_to_class(contracts, SymbolRef(full_module, segments[-1]))
    for split in range(len(segments) - 2, 0, -1):
        prefix_module = ".".join(segments[:split])
        if contracts.project.source_unit(prefix_module) is not None:
            owner = _resolve_symbol_to_class(contracts, SymbolRef(prefix_module, segments[split]))
            return _SymbolResolution(None, in_project=owner.in_project)
    return _SymbolResolution(None, in_project=False)


def _resolve_symbol_to_class(contracts: DeclaredContracts, symbol: SymbolRef) -> _SymbolResolution:
    seen: set[SymbolRef] = set()
    current = symbol
    for _ in range(_MAX_RESOLUTION_DEPTH):
        if current in seen:
            return _SymbolResolution(None, in_project=True)
        seen.add(current)
        if (provider := contracts.project.source_unit(current.module)) is None:
            return _SymbolResolution(None, in_project=False)
        if (declaration := _local_class(provider, current.name)) is not None:
            return _SymbolResolution(DeclaredClass(provider, declaration), in_project=True)
        if current.name in _local_names(provider.tree):
            return _SymbolResolution(None, in_project=True)
        reexported = provider.imports.get(current.name)
        if reexported is None or not reexported.name:
            return _SymbolResolution(None, in_project=True)
        current = reexported
    return _SymbolResolution(None, in_project=True)


def _local_class(unit: SourceUnit, name: str) -> ast.ClassDef | None:
    if unit.tree is None:
        return None
    found: ast.ClassDef | None = None
    for stmt in unit.tree.body:
        if isinstance(stmt, ast.ClassDef) and stmt.name == name:
            found = stmt
    return found


def _inherits_from(contracts: DeclaredContracts, target: DeclaredClass, qualified_bases: frozenset[str]) -> bool:
    pending: list[DeclaredClass] = [target]
    seen: set[SymbolRef] = set()
    while pending:
        current = pending.pop()
        if current.unit.module is None:
            continue
        key = SymbolRef(current.unit.module, current.declaration.name)
        if key in seen:
            continue
        seen.add(key)
        imports = (
            contracts.context.module_imports if current.unit is contracts.unit else contracts.imports_for(current.unit)
        )
        for written_base in current.declaration.bases:
            base = written_base.value if isinstance(written_base, ast.Subscript) else written_base
            if imports.resolved_qualified_name(base) in qualified_bases:
                return True
            if (resolved := _resolve_project_symbol(contracts, base, current.unit).resolved_class) is not None:
                pending.append(resolved)
    return False


def _local_names(tree: ast.Module | None) -> frozenset[str]:
    if tree is None:
        return frozenset()
    names: set[str] = set()
    for node in tree.body:
        match node:
            case ast.ClassDef(name=name) | ast.TypeAlias(name=ast.Name(id=name)):
                names.add(name)
            case ast.Assign(targets=targets):
                names.update(target.id for target in targets if isinstance(target, ast.Name))
            case ast.AnnAssign(target=ast.Name(id=name)):
                names.add(name)
            case _:
                continue
    return frozenset(names)
