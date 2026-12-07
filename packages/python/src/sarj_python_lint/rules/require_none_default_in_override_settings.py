from __future__ import annotations

import ast
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._model_scope import (
    field_default,
    field_statements,
    has_default_factory,
    is_none,
    pydantic_models,
    unwrap_annotation,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_OVERRIDE_NAME: Final = re.compile(r"Overrides?(?:Settings|Config|Model)?$")
_MESSAGE = (
    "Field `{name}` of override model `{model}` defaults to something other than None, so an override that leaves it "
    "out still replaces the value below it. Type it `... | None = None` and fall back when it is None."
)
_BAD = "from pydantic import BaseModel\nclass RetrySettingsOverride(BaseModel):\n    max_attempts: int = 3\n"
_GOOD = "from pydantic import BaseModel\nclass RetrySettingsOverride(BaseModel):\n    max_attempts: int | None = None\n"


@final
class RequireNoneDefaultInOverrideSettings(Rule):
    id = "require-none-default-in-override-settings"
    code = "SARJ683"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Fields of an override settings model must default to None so an omitted field keeps the lower level.",
        rationale=(
            "An override layer says what a user changed. A field with a concrete default silently overwrites the "
            "lower-level value every time the override is saved without it, and None is the only value "
            "that can mean 'not overridden'."
        ),
        remediation="Declare every override field as `T | None = None` and resolve None to the lower level on read.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Override models are same-file Pydantic models or settings whose class name ends in `Override` or "
                "`Overrides` (optionally followed by `Settings`, `Config` or `Model`). "
                "Names alone cannot prove intent, so a model that is not an override layer needs a suppression."
            ),
            (
                "Fields with a default other than None, including `default_factory`, are reported; fields with no "
                "default are not, because a required identifier can be legitimate."
            ),
            (
                "`Literal` fields are skipped, since a fixed discriminator is not an overridable value. The rule "
                "assumes the override is merged by field presence; code that merges with "
                "`model_dump(exclude_unset=True)` never copies a default, so the defaults are harmless there and the "
                "finding is only a risk marker."
            ),
            "Private and ClassVar attributes, tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="override-field-with-default",
                title="An override field has a concrete default",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/models.py", _BAD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="override-field-defaults-to-none",
                title="Every override field defaults to None",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/models.py", _GOOD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        findings: list[Diagnostic] = []
        for model in pydantic_models(context).values():
            if not _OVERRIDE_NAME.search(model.node.name):
                continue
            for field in field_statements(model.node):
                if field.value is None or _is_literal(field.annotation) or not _concrete_default(field.value):
                    continue
                if context.suppressions.is_suppressed(field.lineno, self.code):
                    continue
                findings.append(
                    Diagnostic(
                        context.path,
                        field.lineno,
                        field.col_offset + 1,
                        self.code,
                        _MESSAGE.format(name=ast.unparse(field.target), model=model.node.name),
                        severity=Severity.WARNING,
                    )
                )
        return findings


def _is_literal(annotation: ast.expr) -> bool:
    core = unwrap_annotation(annotation).core
    return isinstance(core, ast.Subscript) and terminal_name(core.value) == "Literal"


def _concrete_default(value: ast.expr) -> bool:
    if has_default_factory(value):
        return True
    default = field_default(value)
    return default is not None and not is_none(default)
