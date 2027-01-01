from pathlib import Path

import pytest

from sarj_standards.libs.linting import textlint


def _finding_lines(tmp_path: Path, command: str) -> list[int]:
    path = tmp_path / "tests" / "policy.test.sh"
    path.parent.mkdir()
    path.write_text(f"#!/bin/sh\n{command}\n", encoding="utf-8")
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({"iac-source-coupled-test"}))
    return [finding.line for finding in findings]


@pytest.mark.parametrize(
    "command",
    [
        "sed -i s/old/new/ iac/main.tfvars",
        'sed -i "s|YOUR_NAMESPACE|${NAMESPACE}|g" "${MODULE_DIR}/main.auto.tfvars"',
        "sed -i.bak s/old/new/ iac/main.tfvars",
        "sed -i '' s/old/new/ iac/main.tfvars",
        "sed -i -e s/old/new/ iac/main.tfvars",
        "sed -e s/old/new/ -i iac/main.tfvars",
        "sed -es/old/new/ -i iac/main.tfvars",
        "sed -i`date +%s` s/old/new/ iac/main.tfvars",
        "sed -e -- -i iac/main.tfvars",
        "sed -Ei s/old/new/ iac/main.tfvars",
        "sed -ni /resource/p iac/main.tfvars",
        "sed -in /resource/p iac/main.tfvars",
        "sed --in-place s/old/new/ iac/main.tfvars",
        "sed --in-place=.bak s/old/new/ iac/main.tfvars",
        "sed s/old/new/ iac/main.tfvars -i",
        "sudo sed -i s/old/new/ iac/main.tfvars",
    ],
)
def test_allows_in_place_sed_edits(tmp_path: Path, command: str) -> None:
    assert _finding_lines(tmp_path, command) == []


@pytest.mark.parametrize(
    "command",
    [
        "sed -n /resource/p iac/main.tfvars",
        "sed -n s/-i/x/p iac/main.tfvars",
        "sed -n /resource/p iac/main-i.tfvars",
        "sed -n -e i iac/main.tfvars",
        "sed -ei iac/main.tfvars",
        "sed -nei iac/names.txt iac/main.tfvars",
        "sed -f i iac/main.tfvars",
        "sed -f -i iac/main.tfvars",
        "sed -nf -i iac/names.txt iac/main.tfvars",
        "sed --file -i iac/main.tfvars",
        "sed -n -e -i iac/main.tfvars",
        "sed --expression -i iac/main.tfvars",
        "sed --expression=-i iac/main.tfvars",
        "sed -n -- /resource/p -i iac/main.tfvars",
        "sed -n $(grep -i resource names)p iac/main.tfvars",
        "sed -n `grep -in resource names`p iac/main.tfvars",
        "sed -n -e `grep -in resource names`p iac/main.tfvars",
        "sed -n -f <(grep -in resource names) iac/main.tfvars",
        "sed -n /resource/p iac/main.tfvars > >(grep -i resource)",
        "sed -n /resource/p iac/main.tfvars |& grep -i resource",
        "sed -n /resource/p iac/main.tfvars & grep -i resource names",
        "sed -i s/old/new/ iac/main.tfvars && grep -q new iac/main.tfvars",
        "sed -i s/old/new/ iac/main.tfvars; sed -n /new/p iac/main.tfvars",
    ],
)
def test_reports_sed_that_prints_iac_source(tmp_path: Path, command: str) -> None:
    assert _finding_lines(tmp_path, command) == [2]
