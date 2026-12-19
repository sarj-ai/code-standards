from __future__ import annotations

from typing import TYPE_CHECKING

from .contracts import (
    AutofixPolicy as AutofixPolicy,
    CatalogRule as CatalogRule,
    DefaultLevel as DefaultLevel,
    EvaluationCase as EvaluationCase,
    ExpectedOutcome as ExpectedOutcome,
    Finding as Finding,
    Language as Language,
    MessageId as MessageId,
    RuleCategory as RuleCategory,
    RuleEngine as RuleEngine,
    RuleExample as RuleExample,
    RuleId as RuleId,
    RuleOrigin as RuleOrigin,
    RuleProblem as RuleProblem,
    RuleSelection as RuleSelection,
    RuleSelector as RuleSelector,
    RuleSpec as RuleSpec,
    RuleStatus as RuleStatus,
    https_url as https_url,
    problem_key as problem_key,
    relative_path as relative_path,
)


if TYPE_CHECKING:
    from .catalog import (
        DocumentedRule as DocumentedRule,
        RuleCatalog as RuleCatalog,
        RuleCatalogDocument as RuleCatalogDocument,
    )
    from .corpus_runner import (
        CorpusBatchResult as CorpusBatchResult,
        CorpusLintError as CorpusLintError,
        IsolatedCorpusReport as IsolatedCorpusReport,
        run_isolated_corpora as run_isolated_corpora,
    )
    from .evaluation import (
        CaseEvaluation as CaseEvaluation,
        EvaluationEvidence as EvaluationEvidence,
        EvaluationReport as EvaluationReport,
        EvaluationThresholds as EvaluationThresholds,
        PromotionDecision as PromotionDecision,
        RuleEvaluator as RuleEvaluator,
        evaluate as evaluate,
    )


__all__ = (  # sarj-noqa: SARJ438 -- PEP 562 needs explicit exports to preserve the package API while loading heavy submodules lazily.
    "AutofixPolicy",
    "CaseEvaluation",
    "CatalogRule",
    "CorpusBatchResult",
    "CorpusLintError",
    "DefaultLevel",
    "DocumentedRule",
    "EvaluationCase",
    "EvaluationEvidence",
    "EvaluationReport",
    "EvaluationThresholds",
    "ExpectedOutcome",
    "Finding",
    "IsolatedCorpusReport",
    "Language",
    "MessageId",
    "PromotionDecision",
    "RuleCatalog",
    "RuleCatalogDocument",
    "RuleCategory",
    "RuleEngine",
    "RuleEvaluator",
    "RuleExample",
    "RuleId",
    "RuleOrigin",
    "RuleProblem",
    "RuleSelection",
    "RuleSelector",
    "RuleSpec",
    "RuleStatus",
    "evaluate",
    "https_url",
    "problem_key",
    "relative_path",
    "run_isolated_corpora",
)


def __getattr__(name: str) -> object:
    match name:
        case "DocumentedRule" | "RuleCatalog" | "RuleCatalogDocument":
            from . import catalog  # ruff: ignore[import-outside-top-level] -- keep catalog loading off lightweight contract imports.

            return {
                "DocumentedRule": catalog.DocumentedRule,
                "RuleCatalog": catalog.RuleCatalog,
                "RuleCatalogDocument": catalog.RuleCatalogDocument,
            }[name]
        case "CorpusBatchResult" | "CorpusLintError" | "IsolatedCorpusReport" | "run_isolated_corpora":
            from . import corpus_runner  # ruff: ignore[import-outside-top-level] -- keep corpus runner loading off lightweight contract imports.

            return {
                "CorpusBatchResult": corpus_runner.CorpusBatchResult,
                "CorpusLintError": corpus_runner.CorpusLintError,
                "IsolatedCorpusReport": corpus_runner.IsolatedCorpusReport,
                "run_isolated_corpora": corpus_runner.run_isolated_corpora,
            }[name]
        case (
            "CaseEvaluation"
            | "EvaluationEvidence"
            | "EvaluationReport"
            | "EvaluationThresholds"
            | "PromotionDecision"
            | "RuleEvaluator"
            | "evaluate"
        ):
            from . import evaluation  # ruff: ignore[import-outside-top-level] -- keep evaluation loading off lightweight contract imports.

            return {
                "CaseEvaluation": evaluation.CaseEvaluation,
                "EvaluationEvidence": evaluation.EvaluationEvidence,
                "EvaluationReport": evaluation.EvaluationReport,
                "EvaluationThresholds": evaluation.EvaluationThresholds,
                "PromotionDecision": evaluation.PromotionDecision,
                "RuleEvaluator": evaluation.RuleEvaluator,
                "evaluate": evaluation.evaluate,
            }[name]
        case _:
            msg = f"module 'sarj_standards.libs.rules' has no attribute {name!r}"
            raise AttributeError(msg)


def __dir__() -> list[str]:
    return sorted(
        set(
            globals(  # sarj-noqa: SARJ557 -- Preserve introspection of the lazy public module namespace.
            )
        ).union(__all__)
    )
