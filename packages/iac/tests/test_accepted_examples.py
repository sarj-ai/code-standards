from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import ExampleOutcome
from sarj_iac_lint.rules import REGISTRY
from sarj_iac_lint.rules.no_delayed_module_reads import NoDelayedModuleReads
from sarj_iac_lint.rules.no_unreachable_environment_default import NoUnreachableEnvironmentDefault
from sarj_iac_lint.rules.no_unused_module_default import NoUnusedModuleDefault


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint.rule_base import RuleExample


@dataclass(frozen=True, slots=True)
class _Declared:
    codes: frozenset[str]
    reason: str


type _ProjectRule = type[NoUnusedModuleDefault | NoDelayedModuleReads | NoUnreachableEnvironmentDefault]

_MODULE_GRAPH_RULES: tuple[_ProjectRule, ...] = (NoUnusedModuleDefault, NoDelayedModuleReads)
_PROJECT_RULES: tuple[_ProjectRule, ...] = (*_MODULE_GRAPH_RULES, NoUnreachableEnvironmentDefault)
_ONE_FILE_LAYOUT = _Declared(frozenset({"SARJ224"}), "A one-file example declares its inputs beside their use.")
_COMMENT = _Declared(frozenset({"SARJ216"}), "The rule shows which comments it keeps; SARJ216 bans every comment.")
_BOOLEAN = _Declared(frozenset({"SARJ220"}), "The rule compares assignments; the Boolean has no stated lifetime.")
_OPTIONAL = _Declared(frozenset({"SARJ221"}), "The example needs an optional instance, which SARJ221 asks to review.")
_DECLARED = {
    ("SARJ202", "reason-comment"): _COMMENT,
    ("SARJ202", "descriptive-section-comment"): _COMMENT,
    ("SARJ205", "declared-auto-loaded-assignment"): _BOOLEAN,
    ("SARJ205", "default-is-an-active-environment-choice"): _BOOLEAN,
    ("SARJ205", "declared-assignment"): _BOOLEAN,
    ("SARJ207", "group-heading"): _COMMENT,
    ("SARJ207", "provider-constraint"): _COMMENT,
    ("SARJ207", "generated-block-header"): _COMMENT,
    ("SARJ209", "nullable-boolean-null-guard"): _Declared(
        frozenset({"SARJ220", "SARJ222"}),
        "The guard is not redundant, but SARJ222 bans it; it needs a Boolean, whose lifetime SARJ220 wants stated.",
    ),
    ("SARJ210", "terraform-data-provisioning-condition"): _Declared(
        frozenset({"SARJ222"}), "SARJ210 leaves provisioning conditions to SARJ222."
    ),
    ("SARJ245", "null-absence"): _OPTIONAL,
    ("SARJ262", "splat-output"): _OPTIONAL,
}
_NO_MODULE_GRAPH = frozenset(
    {
        ("SARJ202", "descriptive-section-comment"),
        ("SARJ204", "module-input-passed-from-tfvars"),
        ("SARJ215", "explicit-selected-value"),
        ("SARJ229", "resource-reference"),
        ("SARJ257", "referenced-namespace"),
        ("SARJ262", "splat-output"),
        ("SARJ281", "job-manifest-with-deadline"),
    }
)


def _reported(directory: Path, example: RuleExample, project_rules: tuple[_ProjectRule, ...]) -> frozenset[str]:
    for name, source in example.files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    findings = analyze(list(REGISTRY), [directory / name for name in example.files])
    return frozenset(hit.code for hit in findings) | _project_reported(directory, example, project_rules)


def _sources(example: RuleExample) -> dict[PurePosixPath, str]:
    return {PurePosixPath(name): source for name, source in example.files.items()}


def _project_reported(directory: Path, example: RuleExample, rules: tuple[_ProjectRule, ...]) -> frozenset[str]:
    return frozenset(hit.code for rule in rules for hit in rule.check_project(directory, _sources(example)))


def test_project_rules_report_their_rejected_examples(tmp_path: Path) -> None:
    rejected = {
        (rule.code, name): _project_reported(tmp_path, example, _PROJECT_RULES)
        for rule in _PROJECT_RULES
        for name, example in rule.public_examples().items()
        if example.outcome is ExampleOutcome.MATCH
    }
    assert {code for code, _ in rejected} == {rule.code for rule in _PROJECT_RULES}
    assert rejected == {(code, name): {code} for code, name in rejected}


def test_incomplete_examples_have_no_module_graph(tmp_path: Path, subtests: pytest.Subtests) -> None:
    rules = {rule.code: rule for rule in REGISTRY.values()}
    for code, name in sorted(_NO_MODULE_GRAPH):
        for graph_rule in _MODULE_GRAPH_RULES:
            with (
                subtests.test(code=code, name=name, rule=graph_rule.id),
                pytest.raises(ValueError, match=r"Terraform|module"),
            ):
                graph_rule.check_project(tmp_path, _sources(rules[code].public_examples()[name]))


def test_accepted_examples_pass_every_rule(tmp_path: Path) -> None:
    reported = {
        (rule.code, name): _reported(
            tmp_path / rule.code / name,
            example,
            (NoUnreachableEnvironmentDefault,) if (rule.code, name) in _NO_MODULE_GRAPH else _PROJECT_RULES,
        )
        for rule in REGISTRY.values()
        for name, example in rule.public_examples().items()
        if example.outcome is ExampleOutcome.NO_MATCH
    }
    one_file = {code for (code, _), codes in reported.items() if codes & _ONE_FILE_LAYOUT.codes}
    assert one_file, "no accepted example needs the one-file exception any more"
    assert one_file.isdisjoint(_ONE_FILE_LAYOUT.codes)
    extra = {key: codes - _ONE_FILE_LAYOUT.codes for key, codes in reported.items()}
    assert {key: codes for key, codes in extra.items() if codes} == {
        key: declared.codes for key, declared in _DECLARED.items()
    }
