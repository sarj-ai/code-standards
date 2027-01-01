from dataclasses import dataclass
from typing import TYPE_CHECKING

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import ExampleOutcome
from sarj_iac_lint.rules import REGISTRY


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint.rule_base import RuleExample


@dataclass(frozen=True, slots=True)
class _Declared:
    codes: frozenset[str]
    reason: str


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
        frozenset({"SARJ220", "SARJ222"}), "The guard is not redundant, but SARJ222 bans it as a guard."
    ),
    ("SARJ210", "terraform-data-provisioning-condition"): _Declared(
        frozenset({"SARJ222"}), "SARJ210 leaves provisioning conditions to SARJ222."
    ),
    ("SARJ222", "ordinary-declaration"): _OPTIONAL,
    ("SARJ245", "null-absence"): _OPTIONAL,
    ("SARJ262", "splat-output"): _OPTIONAL,
}


def _reported(directory: Path, example: RuleExample) -> frozenset[str]:
    for name, source in example.files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    return frozenset(hit.code for hit in analyze(list(REGISTRY), [directory / name for name in example.files]))


def test_accepted_examples_pass_every_rule(tmp_path: Path) -> None:
    reported = {
        (rule.code, name): _reported(tmp_path / rule.code / name, example)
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
