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
from sarj_python_lint.rules._model_scope import (
    SPREAD,
    config_entries,
    enables_validate_assignment,
    module_config_constants,
    mutates_itself,
    pydantic_models,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_NAME: Final = re.compile(r"(?:Config|Settings)$")
_BASE_NAME: Final = re.compile(r"^_?Base|Base$")
_MESSAGE = (
    "`{name}` is a configuration model that does not set `frozen` in its model config. Set `frozen=True` so the "
    "values cannot change after startup, or `frozen=False` to record that mutation is intended."
)
_BAD = "from pydantic import BaseModel\nclass RetryConfig(BaseModel):\n    attempts: int\n"
_GOOD = (
    "from pydantic import BaseModel, ConfigDict\n"
    "class RetryConfig(BaseModel):\n"
    "    model_config = ConfigDict(frozen=True)\n"
    "    attempts: int\n"
)


@final
class RequireExplicitFrozenSettingsModel(Rule):
    id = "require-explicit-frozen-settings-model"
    code = "SARJ684"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Pydantic Config and Settings classes must set frozen explicitly in model_config.",
        rationale=(
            "Configuration is read at startup and shared. A mutable model lets any caller change a value that other "
            "code already read, and leaving `frozen` unset hides whether that was a decision."
        ),
        remediation=(
            "Add `model_config = ConfigDict(frozen=True)` (or `SettingsConfigDict(frozen=True)`), or `frozen=False` "
            "where mutation is part of the design."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Classes are same-file Pydantic models or settings, directly or through same-file bases, whose name "
                "ends in `Config` or `Settings` (`RootModel` included). A `frozen` entry, with either value, in the "
                "class's own `model_config` (`ConfigDict(...)`, `dict(...)` or a dict literal), in an inner "
                "`class Config:`, in class keywords or in a same-file base counts. Nested classes are not inspected."
            ),
            (
                "A `model_config` built with `**` unpacking or from a non-literal expression abstains. Bases imported "
                "from other modules are not followed, so their `frozen` setting is unknown and such classes are not "
                "inspected unless they also derive from a source-proven Pydantic base."
            ),
            (
                "A class with a method that assigns `self.<attribute>`, or that enables `validate_assignment`, is "
                "treated as mutable by design and skipped, since freezing it would break that method."
            ),
            "Classes named Base... or ...Base are skipped as shared bases; their subclasses are inspected.",
            "Tests and generated files are excluded.",
        ),
        examples={
            "config-without-frozen": RuleExample(
                title="A configuration model leaves frozen unset",
                outcome=ExampleOutcome.MATCH,
                files={"app/config.py": _BAD},
                focus_path="app/config.py",
                expected_count=1,
                public=True,
            ),
            "config-with-frozen": RuleExample(
                title="The configuration model is frozen explicitly",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/config.py": _GOOD},
                focus_path="app/config.py",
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
        models = pydantic_models(context)
        module_configs = module_config_constants(context.tree)
        findings: list[Diagnostic] = []
        for model in models.values():
            node = model.node
            if (
                not (model.settings or _NAME.search(node.name))
                or _BASE_NAME.search(node.name)
                or context.suppressions.is_suppressed(node.lineno, self.code)
            ):
                continue
            entries = config_entries(node, models, module_configs=module_configs)
            if "frozen" in entries or SPREAD in entries or enables_validate_assignment(entries) or mutates_itself(node):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    node.lineno,
                    node.col_offset + 1,
                    self.code,
                    _MESSAGE.format(name=node.name),
                    severity=Severity.ERROR,
                )
            )
        return findings
