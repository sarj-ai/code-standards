from pathlib import Path
from textwrap import indent
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.text_rules import cronjob_deadline
from sarj_standards.libs.linting.text_rules.cronjob_deadline import CronjobDeadline
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


if TYPE_CHECKING:
    from sarj_standards.libs.linting.text_rule_base import Rule

_PATH = Path("deploy/backup.yaml")
_CRONJOB = """apiVersion: batch/v1
kind: CronJob
metadata:
  name: backup
spec:
  schedule: "0 2 * * *"
  concurrencyPolicy: Forbid
  jobTemplate:
    spec:
      backoffLimit: 1
      template:
        spec:
          restartPolicy: Never
          containers:
            - name: dump
              image: example/backup
"""
_JOB_SPEC_LINE = 10


@pytest.fixture
def rule() -> Rule:
    return CronjobDeadline()


def _lines(rule: Rule, source: str, path: Path = _PATH) -> list[int]:
    return [finding.line for finding in rule.check(path, source)]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:cronjob-deadline"))
    assert rule.spec.default_level is DefaultLevel.WARNING
    verify_examples(rule.spec.examples, rule.analyze)


def test_text_checker_reads_every_yaml_file(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for name in ("backup.yaml", "k8s/base/backup.yml"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_CRONJOB)
        with subtests.test(name=name):
            findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"cronjob-deadline"}))
            assert [(finding.line, finding.code) for finding in findings] == [(_JOB_SPEC_LINE, "SARJ352")]


def test_reports_a_missing_deadline(rule: Rule, subtests: pytest.Subtests) -> None:
    for old, new in (
        ("batch/v1", "batch/v1beta1"),
        ("kind: CronJob", 'kind: "CronJob"'),
        ("backoffLimit: 1", "activeDeadlineSeconds: null"),
        ("backoffLimit: 1", "activeDeadlineSeconds:"),
        ("restartPolicy: Never", "activeDeadlineSeconds: null"),
        ("  concurrencyPolicy: Forbid", "  suspend: false"),
        ("  concurrencyPolicy: Forbid", "  startingDeadlineSeconds: 60"),
        ("name: backup", "name: backup # activeDeadlineSeconds: 60"),
    ):
        with subtests.test(new=new):
            assert _lines(rule, _CRONJOB.replace(old, new)) == [_JOB_SPEC_LINE]


def test_message_names_the_effect_of_the_policy(rule: Rule, subtests: pytest.Subtests) -> None:
    for policy, effect in (
        ("concurrencyPolicy: Forbid", "blocks every later run"),
        ("concurrencyPolicy: Allow", "pile up"),
        ("timeZone: Etc/UTC", "pile up"),
        ("concurrencyPolicy: Replace", "replaced by the next one"),
    ):
        with subtests.test(policy=policy):
            (finding,) = rule.check(_PATH, _CRONJOB.replace("concurrencyPolicy: Forbid", policy))
            assert effect in finding.message
            assert "Set activeDeadlineSeconds in spec.jobTemplate.spec" in finding.message


def test_accepts_bounded_partial_and_other_objects(rule: Rule, subtests: pytest.Subtests) -> None:
    for old, new in (
        ("backoffLimit: 1", "activeDeadlineSeconds: 3600"),
        ("backoffLimit: 1", "activeDeadlineSeconds: ${DEADLINE}"),
        ("restartPolicy: Never", "activeDeadlineSeconds: 3600"),
        ("  concurrencyPolicy: Forbid", "  suspend: true"),
        ('  schedule: "0 2 * * *"\n', ""),
        ("              image: example/backup\n", ""),
        ("image: example/backup", "image: {{ .Values.image }}"),
        ("batch/v1", "run.googleapis.com/v1"),
        ("apiVersion: batch/v1\n", ""),
        ("kind: CronJob", "kind: ScheduledJob # kind: CronJob"),
        ("      backoffLimit: 1\n", "{{- with .Values.deadline }}\n      activeDeadlineSeconds: {{ . }}\n{{- end }}\n"),
        ("jobTemplate:\n    spec:", "jobTemplate:\n    other:"),
        ("  name: backup", "  name: backup\n  name: other\nkind: CronJob"),
    ):
        with subtests.test(new=new):
            assert _lines(rule, _CRONJOB.replace(old, new)) == []


def test_reads_every_document_and_list_item(rule: Rule) -> None:
    bounded = _CRONJOB.replace("backoffLimit: 1", "activeDeadlineSeconds: 60")
    items = indent(_CRONJOB, "    ").replace("    apiVersion", "  - apiVersion", 1)
    broken = "kind: CronJob\njobTemplate: {{ x\n"
    source = f"{broken}---\n{_CRONJOB}--- # bounded\n{bounded}---\napiVersion: v1\nkind: List\nitems:\n{items}"
    lines = source.splitlines()
    found = _lines(rule, source)
    assert found == [13, 50]
    assert [lines[line - 1].strip() for line in found] == ["backoffLimit: 1"] * 2


def test_reads_merged_keys(rule: Rule) -> None:
    defaults = "      <<: {activeDeadlineSeconds: 60}\n      backoffLimit: 1"
    assert _lines(rule, _CRONJOB.replace("      backoffLimit: 1", defaults)) == []


def test_reads_yaml_only(rule: Rule, subtests: pytest.Subtests) -> None:
    for name in ("backup.yaml.j2", "backup.md", "main.tf"):
        with subtests.test(name=name):
            assert _lines(rule, _CRONJOB, Path(name)) == []


def test_skips_yaml_without_a_cronjob_before_parsing(
    rule: Rule, monkeypatch: pytest.MonkeyPatch, subtests: pytest.Subtests
) -> None:
    parsed: list[str] = []
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Proves that the parser is not reached.
        cronjob_deadline, "compose_documents", parsed.append
    )
    for source in (
        "kind: Deployment\njobTemplate: {}\n",
        "description: a CronJob has a jobTemplate\n",
        "resources:\n  - kind: CronJob\n",
    ):
        with subtests.test(source=source):
            assert _lines(rule, source) == []
            assert parsed == []
