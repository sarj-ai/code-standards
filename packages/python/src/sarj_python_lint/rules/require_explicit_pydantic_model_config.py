import ast
from collections.abc import Mapping
import re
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
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._frozen_config_fix import FrozenConfigFixer
from sarj_python_lint.rules._model_scope import (
    SPREAD,
    config_entries,
    enables_validate_assignment,
    module_config_constants,
    mutates_itself,
    pydantic_models,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._restated_model_config import doubled_settings, repeated_configs, restated_config


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._model_scope import ModelClass
    from sarj_python_lint.rules._restated_model_config import DoubledSettings


_SETTINGS_NAME: Final = re.compile(r"(?:Config|Settings)$")
_BASE_NAME: Final = re.compile(r"^_?Base|Base$")
_ROOT_MODEL_SOURCES: Final = frozenset({"pydantic", "pydantic.main", "pydantic.root_model"})
_RESOLVED_PYDANTIC_BASES: Final = frozenset({"BaseModel", "RootModel", "Generic"})

_BAD_EXAMPLE = """\
from pydantic import BaseModel


class CustomerOrder(BaseModel):
    order_id: str
    total_cents: int
"""

_GOOD_EXAMPLE = """\
from pydantic import BaseModel, ConfigDict


class CustomerOrder(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    order_id: str
    total_cents: int
"""

_RESTATED_EXAMPLE = """\
from pydantic import BaseModel, ConfigDict


class CustomerOrder(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    order_id: str


class PaidOrder(CustomerOrder):
    model_config = ConfigDict(frozen=True, extra="forbid")
    paid_cents: int
"""

_INHERITED_EXAMPLE = """\
from pydantic import BaseModel, ConfigDict


class CustomerOrder(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    order_id: str


class PaidOrder(CustomerOrder):
    paid_cents: int
"""

_DOUBLED_EXAMPLE = """\
from pydantic import BaseModel, ConfigDict


class CustomerOrder(BaseModel, frozen=True):
    model_config = ConfigDict(frozen=True, extra="forbid")
    order_id: str
"""

_SPLIT_EXAMPLE = """\
from pydantic import BaseModel, ConfigDict


class CustomerOrder(BaseModel, frozen=True):
    model_config = ConfigDict(extra="forbid")
    order_id: str
"""

_BAD_PRIVATE = """\
from pydantic import BaseModel, ConfigDict


class _Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    total_cents: int
"""

_REPEATED_EXAMPLE = """\
from pydantic import BaseModel, ConfigDict


class OrderPlaced(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    order_id: str


class OrderPaid(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    paid_cents: int


class OrderPacked(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    parcel_count: int


class OrderShipped(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    carrier: str


class OrderReturned(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    reason: str
"""

_SHARED_EXAMPLE = """\
from pydantic import BaseModel, ConfigDict


class _OrderEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class OrderPlaced(_OrderEvent):
    order_id: str


class OrderPaid(_OrderEvent):
    paid_cents: int


class OrderPacked(_OrderEvent):
    parcel_count: int


class OrderShipped(_OrderEvent):
    carrier: str


class OrderReturned(_OrderEvent):
    reason: str
"""


@final
class RequireExplicitPydanticModelConfig(Rule):
    id = "require-explicit-pydantic-model-config"
    code = "SARJ715"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare explicit frozen and extra policy in model_config on Pydantic domain models.",
        rationale=(
            "Pydantic BaseModel defaults to mutable instances (`frozen=False`) and silently drops unknown keys "
            "(`extra='ignore'`). Leaving both implicit hides accidental mutation and lets misspelled or drifted "
            "boundary payloads pass validation silently."
        ),
        remediation=(
            "Set `model_config = ConfigDict(frozen=True, extra='forbid')` (or explicitly declare `frozen=False` "
            "or `extra='ignore'` when mutability or open payloads are intentional). On `RootModel`, set `frozen` "
            "explicitly (`extra` is not supported on `RootModel`). A subclass inherits these settings: write only the "
            "ones that differ from its parent. When many models of a module need the same settings, write them once on a "
            "private base model."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Inspects module-level Pydantic `BaseModel` and `RootModel` subclasses whose bases resolve to "
                "`BaseModel`, `RootModel`, `Generic`, or same-file Pydantic models. Subclasses of imported custom "
                "base models are skipped because their inherited `model_config` is not visible locally."
            ),
            (
                "Skips `BaseSettings` subclasses and models named `*Config` or `*Settings` (covered by `SARJ684`), "
                "shared base classes named `Base*` or `*Base`, and models whose `model_config` uses `**` unpacking "
                "or a non-literal expression."
            ),
            (
                "A model whose methods assign to `self.<attr>` or that sets `validate_assignment` is treated as "
                "mutable by design and is only checked for `extra`. `RootModel` subclasses are only checked for "
                "`frozen` because Pydantic rejects `extra` on `RootModel`."
            ),
            "Tests, test-support modules, and generated files are excluded.",
            (
                "A subclass whose `model_config` only repeats settings it inherits receives a warning, whatever its name. "
                "It must have one base, defined earlier in the same file, and every setting in that chain must be a "
                "constant passed to `ConfigDict` or `SettingsConfigDict`, directly or through a module constant. Class "
                "keywords, an inner `Config` class, unpacking, several bases and computed values abstain, and a "
                "`model_config` with at least one new or different setting is not reported."
            ),
            (
                "A model that sets one setting both as a class keyword and in its `model_config` receives a warning, because "
                "Pydantic then uses the class keyword and ignores the other. Both must be constants, and the `model_config` a "
                "`ConfigDict` or `SettingsConfigDict` call or a module constant holding one. A class keyword that changes a "
                "setting of such a shared constant is not reported."
            ),
            (
                "Five or more models of one module that write the same `model_config` receive one warning, on the first of "
                "them, and a suppression there covers the group. `BaseModel` must be their only base, and their settings "
                "constants passed to `ConfigDict` or `SettingsConfigDict`. Models that share a module constant and equal "
                "settings in different modules are not reported."
            ),
            (
                "When only `frozen` is missing, the suggested edit sets `frozen=True` on a private model whose file never writes or deletes an "
                "attribute (except `self.name` in a method of a class that is not a model), subclasses the model, names it through an import or attribute, assigns it to another name, reads a `model_config` or builds the "
                "model at import time, when that adds no `SARJ728` mutable field finding."
            ),
            (
                "No edit is suggested for a model whose body holds anything but public fields, methods and `model_config`. The check "
                "reads direct uses of the class name: it does not see reflection, a model passed as `self` to another "
                "class's method, a write made outside the file, including by a library that calls `setattr`, or a model "
                "built or subclassed through a helper or a type alias."
            ),
            (
                "The edit is not applied automatically, because an instance can reach another file. A write to a field "
                "there raises `ValidationError` once the model is frozen."
            ),
            (
                "Freezing makes instances hashable by their fields: they become valid set items and dictionary keys, and "
                "Pydantic shares a hashable one used as a default instead of copying it, along with any mutable object it holds."
            ),
        ),
        examples={
            "model-without-config": RuleExample(
                title="A domain BaseModel leaves frozen and extra implicit",
                outcome=ExampleOutcome.MATCH,
                files={"app/orders.py": _BAD_EXAMPLE},
                focus_path="app/orders.py",
                expected_count=1,
                public=True,
            ),
            "private-model-without-frozen": RuleExample(
                title="A private model that nothing writes to leaves frozen implicit",
                outcome=ExampleOutcome.MATCH,
                files={"app/receipts.py": _BAD_PRIVATE},
                focus_path="app/receipts.py",
                expected_count=1,
            ),
            "model-with-explicit-config": RuleExample(
                title="A domain BaseModel declares frozen=True and extra='forbid'",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/orders.py": _GOOD_EXAMPLE},
                focus_path="app/orders.py",
                expected_count=0,
                public=True,
            ),
            "subclass-repeats-config": RuleExample(
                title="A subclass writes the settings of its parent again",
                outcome=ExampleOutcome.MATCH,
                files={"app/orders.py": _RESTATED_EXAMPLE},
                focus_path="app/orders.py",
                expected_count=1,
            ),
            "subclass-inherits-config": RuleExample(
                title="A subclass inherits the settings of its parent",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/orders.py": _INHERITED_EXAMPLE},
                focus_path="app/orders.py",
                expected_count=0,
            ),
            "models-repeat-config": RuleExample(
                title="Five models of a module write the same settings",
                outcome=ExampleOutcome.MATCH,
                files={"app/order_events.py": _REPEATED_EXAMPLE},
                focus_path="app/order_events.py",
                expected_count=1,
            ),
            "models-share-base": RuleExample(
                title="Five models of a module inherit the settings from a private base model",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/order_events.py": _SHARED_EXAMPLE},
                focus_path="app/order_events.py",
                expected_count=0,
            ),
            "setting-written-twice": RuleExample(
                title="A model sets frozen in its class line and in model_config",
                outcome=ExampleOutcome.MATCH,
                files={"app/orders.py": _DOUBLED_EXAMPLE},
                focus_path="app/orders.py",
                expected_count=1,
            ),
            "settings-split": RuleExample(
                title="A model sets frozen in its class line and extra in model_config",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/orders.py": _SPLIT_EXAMPLE},
                focus_path="app/orders.py",
                expected_count=0,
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
            or "pydantic" not in context.source
        ):
            return []
        models = pydantic_models(context)
        module_configs = module_config_constants(context.tree)
        fixer = FrozenConfigFixer(models, context)
        findings: list[Diagnostic] = []
        for model in models.values():
            node = model.node
            if (restated := restated_config(node, models, module_configs)) is not None and not (
                context.suppressions.is_suppressed(restated.statement.lineno, self.code)
            ):
                findings.append(
                    Diagnostic(
                        context.path,
                        restated.statement.lineno,
                        restated.statement.col_offset + 1,
                        self.code,
                        (
                            f"`{node.name}` repeats settings it already inherits from `{restated.parent}`. Remove its "
                            "`model_config`, or keep only the settings that differ."
                        ),
                        severity=Severity.WARNING,
                    )
                )
            if (doubled := doubled_settings(node, module_configs)) is not None and not (
                context.suppressions.is_suppressed(doubled.statement.lineno, self.code)
            ):
                findings.append(
                    Diagnostic(
                        context.path,
                        doubled.statement.lineno,
                        doubled.statement.col_offset + 1,
                        self.code,
                        _doubled_message(node.name, doubled),
                        severity=Severity.WARNING,
                    )
                )
            if (
                model.settings
                or _SETTINGS_NAME.search(node.name)
                or _BASE_NAME.search(node.name)
                or not _all_bases_resolved(node, models)
                or context.suppressions.is_suppressed(node.lineno, self.code)
            ):
                continue
            entries = config_entries(node, models, module_configs=module_configs)
            if SPREAD in entries:
                continue
            missing = _missing_keys(node, entries, is_root=_is_root_model(node, context, models))
            if not missing:
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    node.lineno,
                    node.col_offset + 1,
                    self.code,
                    _format_message(node.name, missing),
                    severity=Severity.ERROR,
                    fixes=fixer.fixes(model) if missing == ("frozen",) else (),
                )
            )
        findings.extend(_repeated_config_findings(models, context))
        return findings


def _repeated_config_findings(models: Mapping[str, ModelClass], context: PythonFileContext) -> list[Diagnostic]:
    rule = RequireExplicitPydanticModelConfig
    return [
        Diagnostic(
            context.path,
            repeated.statement.lineno,
            repeated.statement.col_offset + 1,
            rule.code,
            (
                f"Several models in this module repeat the `model_config` of `{repeated.first_model}`. Write it once "
                "on a private base model and let them inherit it, so that a different setting stands out."
            ),
            severity=Severity.WARNING,
        )
        for repeated in repeated_configs(models, context)
        if not context.suppressions.is_suppressed(repeated.statement.lineno, rule.code)
    ]


def _all_bases_resolved(
    node: ast.ClassDef, models: Mapping[str, ModelClass], seen: frozenset[str] = frozenset()
) -> bool:
    if node.name in seen:
        return False
    seen |= {node.name}
    for written_base in node.bases:
        match written_base:
            case ast.Subscript(value=base):
                pass
            case base:
                pass
        match base:
            case ast.Name(id=base_name) if base_name in models:
                if not _all_bases_resolved(models[base_name].node, models, seen):
                    return False
            case _ if terminal_name(base) in _RESOLVED_PYDANTIC_BASES:
                pass
            case _:
                return False
    return True


def _is_root_model(node: ast.ClassDef, context: PythonFileContext, models: Mapping[str, ModelClass]) -> bool:
    pending = [node]
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current.name in seen:
            continue
        seen.add(current.name)
        for written_base in current.bases:
            match written_base:
                case ast.Subscript(value=base):
                    pass
                case base:
                    pass
            if context.module_imports.resolves(base, sources=_ROOT_MODEL_SOURCES, symbol="RootModel"):
                return True
            match base:
                case ast.Name(id=base_name) if base_name in models:
                    pending.append(models[base_name].node)
                case _:
                    pass
    return False


def _missing_keys(node: ast.ClassDef, entries: Mapping[str, ast.expr], *, is_root: bool) -> tuple[str, ...]:
    missing: list[str] = []
    if "frozen" not in entries and not enables_validate_assignment(entries) and not mutates_itself(node):
        missing.append("frozen")
    if not is_root and "extra" not in entries:
        missing.append("extra")
    return tuple(missing)


def _doubled_message(name: str, doubled: DoubledSettings) -> str:
    settings = " and ".join(f"`{setting}`" for setting in doubled.names)
    if doubled.differ:
        return (
            f"`{name}` sets {settings} to one value in its class line and another in `model_config`. Pydantic uses the "
            "class line. Keep only the value you want."
        )
    advice = (
        "Keep `frozen` in the class line: Pyright does not read it from `model_config`."
        if "frozen" in doubled.names
        else "Set it in one of them."
    )
    return f"`{name}` sets {settings} in its class line and again in `model_config`. {advice}"


def _format_message(name: str, missing: tuple[str, ...]) -> str:
    if missing == ("frozen", "extra"):
        return (
            f"`{name}` leaves `frozen` and `extra` implicit in `model_config`. Set "
            '`model_config = ConfigDict(frozen=True, extra="forbid")` (or explicitly declare `frozen=False` / '
            '`extra="ignore"` if mutability or open payloads are intended).'
        )
    if missing == ("frozen",):
        return (
            f"`{name}` leaves `frozen` implicit in `model_config`. Set `frozen=True` (or `frozen=False` if "
            "mutability is intended)."
        )
    return (
        f'`{name}` leaves `extra` implicit in `model_config`. Set `extra="forbid"` (or `extra="ignore"` if '
        "unknown keys are intentionally discarded)."
    )
