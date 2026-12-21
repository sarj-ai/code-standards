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
from sarj_python_lint.rules._data_union_producers import ProducerCorrelations
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet


_PATH = "app/usage.py"
_MODEL = (
    "from pydantic import BaseModel\n\n\n"
    "class CallUsage(BaseModel):\n"
    "    llm_input_tokens: int\n"
    "    llm_fallback_input_tokens: int | None = None\n"
    "    llm_fallback_output_tokens: int | None = None\n\n\n"
)
_BAD = _MODEL + (
    "def measured_usage(tokens: int, fallback: tuple[int, int], *, measured: bool) -> CallUsage:\n"
    "    return CallUsage(\n"
    "        llm_input_tokens=tokens,\n"
    "        llm_fallback_input_tokens=fallback[0] if measured else None,\n"
    "        llm_fallback_output_tokens=fallback[1] if measured else None,\n"
    "    )\n\n\n"
    "def counts_only(tokens: int) -> CallUsage:\n"
    "    return CallUsage(llm_input_tokens=tokens)\n"
)
_GOOD = (
    "from pydantic import BaseModel\n\n\n"
    "class FallbackTokens(BaseModel):\n"
    "    input_tokens: int\n"
    "    output_tokens: int\n\n\n"
    "class CallUsage(BaseModel):\n"
    "    llm_input_tokens: int\n"
    "    llm_fallback: FallbackTokens | None = None\n\n\n"
    "def measured_usage(tokens: int, fallback: tuple[int, int], *, measured: bool) -> CallUsage:\n"
    "    tokens_used = FallbackTokens(input_tokens=fallback[0], output_tokens=fallback[1])\n"
    "    return CallUsage(llm_input_tokens=tokens, llm_fallback=tokens_used if measured else None)\n"
)
_INDEPENDENT = _MODEL + (
    "def measured_usage(tokens: int, fallback: tuple[int, int], *, measured: bool) -> CallUsage:\n"
    "    return CallUsage(\n"
    "        llm_input_tokens=tokens,\n"
    "        llm_fallback_input_tokens=fallback[0] if measured else None,\n"
    "        llm_fallback_output_tokens=fallback[1],\n"
    "    )\n"
)
_SEPARATE_CONSTRUCTORS = (
    "from pydantic import BaseModel, NonNegativeInt\n\n\n"
    "class PlaybackCounts(BaseModel):\n"
    "    audio_frames: NonNegativeInt | None\n"
    "    dropped_frames: NonNegativeInt | None\n\n\n"
    "def playback_counts(frames: list[bool] | None) -> PlaybackCounts:\n"
    "    if frames is None:\n"
    "        return PlaybackCounts(audio_frames=None, dropped_frames=None)\n"
    "    return PlaybackCounts(audio_frames=len(frames), dropped_frames=sum(1 for dropped in frames if dropped))\n"
)


@final
class PreferOptionalFieldGroup(ProjectRule):
    id = "prefer-optional-field-group"
    code = "SARJ700"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Group nullable fields that every constructor sets together into one optional nested model.",
        rationale=(
            "When every producer sets several nullable fields under one condition and leaves them all None "
            "otherwise, the flat model still admits a partial set no producer builds; readers must re-check each "
            "field instead of one optional value."
        ),
        remediation=(
            "Move the fields into one nested model with required fields and hold it as one optional field, such as "
            "`llm_fallback: FallbackTokens | None`; keep the flat names on input only while stored or published "
            "payloads migrate."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports passive Pydantic models, dataclasses and TypedDicts with nullable fields "
                "when every project reference is a keyword constructor and no model_copy or replace call rebuilds them."
            ),
            (
                "A guarded group requires the same guard and provably non-None values when it selects the fields. "
                "The rule recognizes literals, known builtin calls, direct `is None` or `is not None` guards, and "
                "non-null builtin annotations on parameters, tuple elements and local function returns. "
                "A constructor can also omit the whole group."
            ),
            (
                "Warns when every constructor explicitly passes either None or a provably non-None value for all "
                "fields in the group and both states occur. Counts from builtin `sum(1 for ...)` without a start "
                "qualify. Missing keywords, unproven expressions, annotation metadata and groups controlled by a "
                "literal tag abstain."
            ),
            "Records SARJ571 reports for a nullable error are skipped. Assignments to local variables are not traced.",
        ),
        examples={
            "fields-set-under-one-guard": RuleExample(
                title="Fallback token counts are set together only when measured",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "one-optional-nested-model": RuleExample(
                title="One optional nested model holds the fields that travel together",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "field-set-unconditionally": RuleExample(
                title="A constructor sets one field without the shared guard",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _INDEPENDENT},
                focus_path=_PATH,
                expected_count=0,
            ),
            "counts-present-in-the-same-constructors": RuleExample(
                title="Separate constructors pass both counts or pass None for both",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _SEPARATE_CONSTRUCTORS},
                focus_path=_PATH,
                expected_count=1,
            ),
        },
    )
    description = documentation.summary

    _producer_correlations: ProducerCorrelations | None = None

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        super().prepare(indexes)
        self._producer_correlations = ProducerCorrelations(indexes, grouped=True)

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or is_test_path(context.path) or "None" not in context.symbol_source:
            return []
        if not any(isinstance(node, ast.ClassDef) for node in tree.body):
            return []
        if (prepared := self._producer_correlations) is not None:
            unit = prepared.project.unit(context.path)
            if len(prepared.project.source_units) > 1 or (unit is not None and unit.module is not None):
                return prepared.group_diagnostics(context, self.code)
        return ProducerCorrelations(DeclaredContracts(context).project, grouped=True).group_diagnostics(
            context, self.code
        )
