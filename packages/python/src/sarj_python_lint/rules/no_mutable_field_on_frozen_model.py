import ast
from enum import StrEnum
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
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._model_scope import config_entries, field_statements, is_classvar, pydantic_models
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._model_scope import ModelClass


_DATACLASS_SOURCES: Final = frozenset({"dataclasses", "pydantic.dataclasses"})
_CONFIG_FACTORIES: Final = frozenset({"ConfigDict", "SettingsConfigDict", "dict"})
_NON_DATACLASS_FIELDS: Final = frozenset({"ClassVar", "InitVar", "KW_ONLY"})
_MUTABLE_SEQUENCES: Final = frozenset(
    {
        "builtins.list",
        "collections.deque",
        "collections.abc.MutableSequence",
        "typing.Deque",
        "typing.List",
        "typing.MutableSequence",
        "typing_extensions.Deque",
        "typing_extensions.List",
        "typing_extensions.MutableSequence",
    }
)
_MUTABLE_MAPPINGS: Final = frozenset(
    {
        "builtins.dict",
        "collections.Counter",
        "collections.OrderedDict",
        "collections.defaultdict",
        "collections.abc.MutableMapping",
        "typing.Counter",
        "typing.DefaultDict",
        "typing.Dict",
        "typing.MutableMapping",
        "typing.OrderedDict",
        "typing_extensions.Counter",
        "typing_extensions.DefaultDict",
        "typing_extensions.Dict",
        "typing_extensions.MutableMapping",
        "typing_extensions.OrderedDict",
    }
)
_MUTABLE_SETS: Final = frozenset(
    {
        "builtins.set",
        "collections.abc.MutableSet",
        "typing.MutableSet",
        "typing.Set",
        "typing_extensions.MutableSet",
        "typing_extensions.Set",
    }
)


class _ContainerKind(StrEnum):
    SEQUENCE = "sequence"
    MAPPING = "mapping"
    SET = "set"


_BAD_DATACLASS = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class OrderSummary:
    order_id: str
    item_ids: list[str]
"""

_GOOD_DATACLASS = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class OrderSummary:
    order_id: str
    item_ids: tuple[str, ...]
"""

_BAD_PYDANTIC = """\
from pydantic import BaseModel, ConfigDict


class FeatureFlags(BaseModel):
    model_config = ConfigDict(frozen=True)
    enabled_names: set[str]
"""

_GOOD_PYDANTIC = """\
from pydantic import BaseModel, ConfigDict


class FeatureFlags(BaseModel):
    model_config = ConfigDict(frozen=True)
    enabled_names: frozenset[str]
"""


@final
class NoMutableFieldOnFrozenModel(Rule):
    id = "no-mutable-field-on-frozen-model"
    code = "SARJ728"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Disallow mutable container fields on frozen dataclasses and Pydantic models.",
        rationale=(
            "Setting `frozen=True` on a dataclass or Pydantic model prevents attribute rebinding, "
            "but mutable container fields (`list`, `dict`, `set`) can still be mutated in place, "
            "breaking value semantics, hashability, and shared-reference safety."
        ),
        remediation=(
            "Use immutable container annotations: `tuple[T, ...]` (or `Sequence[T]`) instead of `list[T]`, "
            "`frozenset[T]` instead of `set[T]`, and `Mapping[K, V]` (or `MappingProxyType[K, V]` on dataclasses) "
            "instead of `dict[K, V]`. In Pydantic v2, `tuple[T, ...]`, `frozenset[T]`, and `Mapping[K, V]` "
            "validate and serialize cleanly to JSON arrays and objects."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks `@dataclass(..., frozen=True)`, `@pydantic.dataclasses.dataclass(..., config=ConfigDict(frozen=True))`, "
                "and same-file Pydantic models configured with `frozen=True` via `ConfigDict`, `SettingsConfigDict`, "
                "`model_config` dict literals, inner `class Config`, class keywords, or a same-file frozen base."
            ),
            (
                "Inspects outer container annotations including inside `T | None`, `Optional[T]`, `Union[...]`, "
                "`Annotated[T, ...]`, and same-file type aliases. Nested mutable containers inside immutable outer "
                "containers (for example `tuple[dict[str, str], ...]`) are not checked."
            ),
            "Excludes `ClassVar`, `InitVar`, `KW_ONLY`, Pydantic private attributes, tests, test support, and generated files.",
        ),
        examples={
            "mutable-list-on-frozen-dataclass": RuleExample(
                scenario="frozen-dataclass",
                title="A frozen dataclass exposes a mutable list field",
                outcome=ExampleOutcome.MATCH,
                files={"app/orders.py": _BAD_DATACLASS},
                focus_path="app/orders.py",
                expected_count=1,
                public=True,
            ),
            "immutable-tuple-on-frozen-dataclass": RuleExample(
                scenario="frozen-dataclass",
                title="A frozen dataclass stores an immutable tuple field",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/orders.py": _GOOD_DATACLASS},
                focus_path="app/orders.py",
                expected_count=0,
                public=True,
            ),
            "mutable-set-on-frozen-pydantic-model": RuleExample(
                scenario="frozen-pydantic",
                title="A frozen Pydantic model exposes a mutable set field",
                outcome=ExampleOutcome.MATCH,
                files={"app/flags.py": _BAD_PYDANTIC},
                focus_path="app/flags.py",
                expected_count=1,
                public=True,
            ),
            "immutable-frozenset-on-frozen-pydantic-model": RuleExample(
                scenario="frozen-pydantic",
                title="A frozen Pydantic model stores an immutable frozenset field",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/flags.py": _GOOD_PYDANTIC},
                focus_path="app/flags.py",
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
            or is_test_path(context.path)
            or is_test_support_path(context.path)
            or "frozen" not in context.symbol_source
        ):
            return []
        models = pydantic_models(context)
        frozen_dataclasses = _frozen_dataclasses(context)
        findings: list[Diagnostic] = []
        for cls in context.nodes(ast.ClassDef):
            is_pydantic_frozen = _is_frozen_pydantic(cls, models)
            is_dc_frozen = cls in frozen_dataclasses
            if not is_pydantic_frozen and not is_dc_frozen:
                continue
            fields = field_statements(cls) if is_pydantic_frozen else _dataclass_fields(cls)
            for statement in fields:
                if not isinstance(statement.target, ast.Name):
                    continue
                if context.suppressions.is_suppressed(statement.lineno, self.code):
                    continue
                mutable_kind = _mutable_container_kind(statement.annotation, context)
                if mutable_kind is None:
                    continue
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=statement.lineno,
                        col=statement.col_offset + 1,
                        code=self.code,
                        severity=Severity.WARNING,
                        message=_message(
                            cls.name,
                            statement.target.id,
                            mutable_kind,
                            is_pydantic=is_pydantic_frozen,
                        ),
                    )
                )
        return sorted(findings, key=lambda item: (item.line, item.col))


def _is_frozen_pydantic(cls: ast.ClassDef, models: dict[str, ModelClass]) -> bool:
    if cls.name not in models:
        return False
    frozen = config_entries(cls, models).get("frozen")
    return isinstance(frozen, ast.Constant) and frozen.value is True


def _frozen_dataclasses(context: PythonFileContext) -> frozenset[ast.ClassDef]:
    if context.tree is None:
        return frozenset()
    frozen_names: set[str] = set()
    frozen_nodes: set[ast.ClassDef] = set()
    for node in context.nodes(ast.ClassDef):
        explicit = _dataclass_frozen_setting(node, context)
        if explicit is True or (
            explicit is None
            and _is_dataclass(node, context)
            and any(isinstance(base, ast.Name) and base.id in frozen_names for base in node.bases)
        ):
            frozen_nodes.add(node)
            frozen_names.add(node.name)
    return frozenset(frozen_nodes)


def _is_dataclass(cls: ast.ClassDef, context: PythonFileContext) -> bool:
    for decorator in cls.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if context.module_imports.resolves(target, sources=_DATACLASS_SOURCES, symbol="dataclass"):
            return True
    return False


def _dataclass_frozen_setting(cls: ast.ClassDef, context: PythonFileContext) -> bool | None:
    for decorator in cls.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        if not context.module_imports.resolves(decorator.func, sources=_DATACLASS_SOURCES, symbol="dataclass"):
            continue
        for keyword in decorator.keywords:
            if (
                keyword.arg == "frozen"
                and isinstance(keyword.value, ast.Constant)
                and type(keyword.value.value) is bool
            ):
                return keyword.value.value
            if keyword.arg == "config":
                setting = _config_frozen_setting(keyword.value)
                if setting is not None:
                    return setting
    return None


def _config_frozen_setting(expr: ast.expr) -> bool | None:
    match expr:
        case ast.Call(func=func, keywords=keywords) if terminal_name(func) in _CONFIG_FACTORIES:
            for keyword in keywords:
                if (
                    keyword.arg == "frozen"
                    and isinstance(keyword.value, ast.Constant)
                    and type(keyword.value.value) is bool
                ):
                    return keyword.value.value
        case ast.Dict(keys=keys, values=values):
            for key, value in zip(keys, values, strict=True):
                if (
                    isinstance(key, ast.Constant)
                    and key.value == "frozen"
                    and isinstance(value, ast.Constant)
                    and type(value.value) is bool
                ):
                    return value.value
        case _:
            return None
    return None


def _dataclass_fields(cls: ast.ClassDef) -> list[ast.AnnAssign]:
    fields: list[ast.AnnAssign] = []
    for statement in cls.body:
        if not isinstance(statement, ast.AnnAssign) or not isinstance(statement.target, ast.Name):
            continue
        name = statement.target.id
        if (name.startswith("__") and name.endswith("__")) or is_classvar(statement.annotation):
            continue
        head = statement.annotation.value if isinstance(statement.annotation, ast.Subscript) else statement.annotation
        if terminal_name(head) in _NON_DATACLASS_FIELDS:
            continue
        fields.append(statement)
    return fields


def _mutable_container_kind(annotation: ast.expr, context: PythonFileContext) -> _ContainerKind | None:
    for member in context.annotation_semantics.transparent_members(annotation):
        if isinstance(member, ast.Constant) and member.value is None:
            continue
        qualified = _outer_qualified_name(member, context)
        if qualified in _MUTABLE_SEQUENCES:
            return _ContainerKind.SEQUENCE
        if qualified in _MUTABLE_MAPPINGS:
            return _ContainerKind.MAPPING
        if qualified in _MUTABLE_SETS:
            return _ContainerKind.SET
    return None


def _outer_qualified_name(node: ast.expr, context: PythonFileContext) -> str | None:
    base = node.value if isinstance(node, ast.Subscript) else node
    if isinstance(base, ast.Name) and context.module_imports.builtin_is_unshadowed(base.id):
        return f"builtins.{base.id}"
    return context.module_imports.resolved_qualified_name(base)


def _message(class_name: str, field_name: str, kind: _ContainerKind, *, is_pydantic: bool) -> str:
    match kind:
        case _ContainerKind.SEQUENCE:
            replacement = "`tuple[T, ...]` (or `Sequence[T]`)"
            note = (
                " Pydantic v2 serializes `tuple[T, ...]` identically to `list[T]` as a JSON array."
                if is_pydantic
                else ""
            )
            container = "mutable sequence"
        case _ContainerKind.SET:
            replacement = "`frozenset[T]`"
            note = " Pydantic v2 serializes `frozenset[T]` as a unique-items JSON array." if is_pydantic else ""
            container = "mutable set"
        case _ContainerKind.MAPPING:
            replacement = "`Mapping[K, V]`" if is_pydantic else "`Mapping[K, V]` (or `MappingProxyType[K, V]`)"
            note = (
                " Pydantic v2 validates and serializes `Mapping[K, V]` as a JSON object while preventing static mutation."
                if is_pydantic
                else ""
            )
            container = "mutable mapping"
    return (
        f"Frozen model `{class_name}` declares {container} field `{field_name}`; "
        f"`frozen=True` only prevents attribute rebinding, not in-place mutation. Prefer {replacement}.{note}"
    )
