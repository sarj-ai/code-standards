from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.shell_ast import ShellSyntaxError
from sarj_standards.libs.linting.text_rules.no_shell_comments import NoShellComments
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:no-shell-comments"))
    verify_examples(rule.spec.examples, rule.analyze)


def test_reports_physical_blocks_and_inline_comments(tmp_path: Path) -> None:
    path = tmp_path / "app.BASH"
    path.write_text(
        "# initial block\r\n"
        "# second line\r\n"
        "\r\n"
        "#\r\n"
        "echo café # inline explanation\r\n"
        "run # another inline explanation\r\n"
        "# another standalone block\r\n"
        "  # still the same block\r\n",
        encoding="utf-8",
        newline="",
    )

    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({NoShellComments.id}))
    assert [(finding.line, finding.code) for finding in findings] == [
        (1, "SARJ325"),
        (4, "SARJ325"),
        (5, "SARJ325"),
        (6, "SARJ325"),
        (7, "SARJ325"),
    ]
    assert textlint.REGISTRY[NoShellComments.id].blocking


def test_skips_files_outside_the_existing_shell_scope() -> None:
    for name in ("app", "app.zsh", "app.bats", "workflow.yml"):
        assert NoShellComments().check(Path(name), "# standalone comment\nif then\n") == []


def test_protects_directives_and_preserves_surrounding_findings() -> None:
    source = (
        "#!/usr/bin/env bash\n"
        "# shellcheck disable=SC1091 # Sourced helper owns its checks.\n"
        "# shfmt -ln=bash\n"
        "#SBATCH --time=00:10:00\n"
        "#PBS -l walltime=00:10:00\n"
        "#BSUB -W 10\n"
        "# before another tool directive\n"
        "# shellcheck shell=bash\n"
        "# after another tool directive\n"
        "run # shellcheck disable=SC2086\n"
        "# shellcheck these files before shipping\n"
        "# shfmt keeps indentation consistent\n"
        "run\n"
    )
    assert [finding.line for finding in NoShellComments().check(Path("app.sh"), source)] == [7, 9, 11]


def test_preserves_inline_tool_directives_without_exempting_prose(tmp_path: Path) -> None:
    source = (
        "# Comment before the tool directives.\n"
        "value=demo # pragma: allowlist secret\n"
        "checksum=demo # pragma: allowlist secret - Public digest.\n"
        "printf thirdparty # codespell:ignore thirdparty,acme\n"
        "printf '%s' '# pragma: allowlist secret' # Explain the output.\n"
        "run # pragma: allowlist secretkeeper\n"
        "run # codespell:ignore-list acme\n"
        "# pragma: allowlist secret\n"
        "run\n"
        "# Comment after the tool directives.\n"
    )
    path = tmp_path / "app.sh"
    path.write_text(source)
    findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({NoShellComments.id}))
    assert [finding.line for finding in findings] == [1, 5, 6, 7, 8, 10]


def test_license_header_exempts_legal_lines_only() -> None:
    source = (
        "#!/usr/bin/env bash\n"
        "# SPDX-License-Identifier: MIT\n"
        "# SPDX-FileCopyrightText: 2026 Example\n"
        "#\n"
        "# Copyright (c) 2026 Example\n"
        "# Permission is hereby granted, free of charge, to any person obtaining a copy\n"
        "# of this software, subject to the following conditions:\n"
        "#\n"
        "# The above copyright notice and this permission notice shall be included in all\n"
        "# copies or substantial portions of the Software.\n"
        "# Fetch the application credentials.\n"
        "run\n"
        "# Copyright 2026 is the fixture value.\n"
    )
    assert [finding.line for finding in NoShellComments().check(Path("app.sh"), source)] == [11, 13]


def test_respects_justified_suppressions_for_the_exact_code() -> None:
    source = (
        "# sarj-noqa: SARJ325 -- Required by the external contract.\n"
        "# preserved first line\n"
        "# preserved second line\n"
        "\n"
        "# sarj-noqa: SARJ304 -- The fixture deliberately reads IaC source.\n"
        "# covered by the new rule\n"
        "run\n"
        "# sarj-noqa: SARJ325\n"
        "# a reason is required\n"
    )
    assert [finding.line for finding in NoShellComments().check(Path("app.sh"), source)] == [6, 8]


def test_preserves_literal_hashes_and_help_heredocs() -> None:
    source = """\
if [[ ${1:-} == --help ]]; then
    cat <<'HELP'
Usage: app
# sarj-noqa: SARJ325 -- this is help data.
# Example 1
# Example 2
HELP
fi
cat <<DATA
# A heredoc heading
$(# A comment inside a heredoc substitution
printf sample)
DATA
printf '%s\\n' '# plain text' "literal # fragment" foo#bar
# A real shell comment next to literal data.
"""
    assert [finding.line for finding in NoShellComments().check(Path("app.sh"), source)] == [15]


@pytest.mark.parametrize("source", ["  #!/usr/bin/env bash\nrun\n", "# !/usr/bin/env bash\nrun\n"])
def test_requires_physical_first_line_shebang(source: str) -> None:
    assert [finding.line for finding in NoShellComments().check(Path("app.sh"), source)] == [1]


def test_propagates_syntax_errors() -> None:
    with pytest.raises(ShellSyntaxError):
        NoShellComments().check(Path("app.sh"), "if then\n")
