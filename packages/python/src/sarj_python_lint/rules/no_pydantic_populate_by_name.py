import ast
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
from sarj_python_lint.rules._pydantic_field_contract import is_config_dict_constructor


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_SPLIT_OPTIONS_SINCE: Final = (2, 11)
_PROJECT: Final = '[project]\nname = "example"\nversion = "0.1"\ndependencies = ["pydantic>=2.11"]\n'


@final
class NoPydanticPopulateByName(Rule):
    id = "no-pydantic-populate-by-name"
    code = "SARJ863"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Use validate_by_name and validate_by_alias instead of Pydantic's populate_by_name.",
        rationale=(
            "Pydantic 2.11 split populate_by_name into validate_by_name and validate_by_alias, and plans to deprecate "
            "the old option in version 3. Until then the old option hides mistakes: with populate_by_name=True, "
            "Pydantic ignores validate_by_alias=False, also when a subclass sets it, and still accepts the alias."
        ),
        remediation=(
            "Write `validate_by_name=True, validate_by_alias=True`, which behaves the same. First check base classes and "
            "subclasses that set one of the three options, because an explicit validate_by_name wins over populate_by_name."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only a literal `populate_by_name=True` passed to Pydantic's ConfigDict or SettingsConfigDict is reported. Dictionaries, class keywords and `populate_by_name=False` are not.",
            "A call that also sets validate_by_name is not reported, because libraries need both options to support Pydantic before 2.11.",
            "The nearest pyproject.toml must require Pydantic 2.11 or later. If it does not name Pydantic, the version in the nearest uv.lock counts. Inline script dependencies are not read.",
            "There is no fix, because base classes and subclasses in other files can change what the replacement does.",
        ),
        examples={
            "old-option": RuleExample(
                title="One option switches two behaviors",
                outcome=ExampleOutcome.MATCH,
                files={
                    "models.py": (
                        "from pydantic import BaseModel, ConfigDict, Field\n\n\n"
                        "class Order(BaseModel):\n"
                        "    model_config = ConfigDict(frozen=True, populate_by_name=True)\n\n"
                        '    order_id: str = Field(alias="orderId")\n'
                    ),
                    "pyproject.toml": _PROJECT,
                },
                focus_path="models.py",
                expected_count=1,
                public=True,
            ),
            "split-options": RuleExample(
                title="Each accepted input has its own option",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "models.py": (
                        "from pydantic import BaseModel, ConfigDict, Field\n\n\n"
                        "class Order(BaseModel):\n"
                        "    model_config = ConfigDict(frozen=True, validate_by_name=True, validate_by_alias=True)\n\n"
                        '    order_id: str = Field(alias="orderId")\n'
                    ),
                    "pyproject.toml": _PROJECT,
                },
                focus_path="models.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "populate_by_name" not in context.symbol_source or context.generated:
            return []
        found = [
            option
            for call in context.nodes(ast.Call)
            if (option := _old_option(call)) is not None
            and is_config_dict_constructor(call.func, context)
            and not context.suppressions.is_suppressed(option.lineno, self.code)
        ]
        if not found or not context.session.python_target.installs_minimum(
            context.path, "pydantic", _SPLIT_OPTIONS_SINCE
        ):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=option.lineno,
                col=option.col_offset + 1,
                code=self.code,
                message=(
                    "`populate_by_name=True` overrides `validate_by_alias=False` and is planned for deprecation; write "
                    "`validate_by_name=True, validate_by_alias=True`."
                ),
                severity=Severity.WARNING,
            )
            for option in found
        ]


def _old_option(call: ast.Call) -> ast.keyword | None:
    options = {keyword.arg: keyword for keyword in call.keywords}
    option = options.get("populate_by_name")
    if option is None or "validate_by_name" in options:
        return None
    match option.value:
        case ast.Constant(value=True):
            return option
        case _:
            return None
