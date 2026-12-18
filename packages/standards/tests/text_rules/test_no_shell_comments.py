from collections.abc import Iterator, Mapping
import itertools
from pathlib import Path

from pydantic import JsonValue
import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import runner, textlint
from sarj_standards.libs.linting.shell_ast import ShellComment, ShellSyntaxError, parse_shell
from sarj_standards.libs.linting.text_rules.no_shell_comments import NoShellComments, fix_shell_comments
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_PATH = Path("app.sh")
_RULE_IDS = ("no-shell-comments",)


@pytest.fixture
def rule() -> NoShellComments:
    return NoShellComments()


def test_documented_examples() -> None:
    selected_rule = selected(RuleSelector.parse("text:no-shell-comments"))
    verify_examples(
        selected_rule.spec.examples,
        selected_rule.analyze,
        expected_code=selected_rule.spec.code,
        fix=selected_rule.fix,
    )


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


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("#\nrun\n", "\nrun\n", id="standalone-bare"),
        pytest.param("  #   \t \nrun\n", "\nrun\n", id="standalone-indented-ws"),
        pytest.param("#\n#\nrun\n", "\n\nrun\n", id="standalone-consecutive-empty"),
        pytest.param("#", "", id="standalone-eof-only"),
        pytest.param("#!/usr/bin/env bash\n#\nrun\n", "#!/usr/bin/env bash\n\nrun\n", id="after-shebang"),
        pytest.param("run #\n", "run\n", id="trailing-bare"),
        pytest.param("run #   \t \n", "run\n", id="trailing-spaces-tabs"),
        pytest.param("run\t#\t\n", "run\n", id="trailing-tab-delimited"),
        pytest.param("run #", "run", id="trailing-no-newline"),
        pytest.param("echo café #   \n", "echo café\n", id="trailing-utf8"),
        pytest.param("echo 🚀 #   \n", "echo 🚀\n", id="trailing-emoji"),
        pytest.param("echo a; #\necho b\n", "echo a;\necho b\n", id="trailing-after-semicolon"),
        pytest.param("echo a;#\necho b\n", "echo a;\necho b\n", id="trailing-adjacent-semicolon"),
        pytest.param("echo a \\\\ #\necho b\n", "echo a \\\\\necho b\n", id="trailing-even-backslashes"),
        pytest.param("x=$(#\necho hi)\n", "x=$(\necho hi)\n", id="trailing-cmd-subst"),
        pytest.param(
            "if true; then #\n  #\n  run #\nfi #\n",
            "if true; then\n\n  run\nfi\n",
            id="compound-if-block",
        ),
        pytest.param(
            "#!/usr/bin/env bash\n#\nrun #\n",
            "#!/usr/bin/env bash\n\nrun\n",
            id="public-example",
        ),
    ],
)
def test_autofix_removes_empty_shell_comments_and_converges(source: str, expected: str, rule: NoShellComments) -> None:
    assert rule.check(_PATH, source)
    fixed = textlint.fix_source(_PATH, source, rule_ids=_RULE_IDS)
    assert fixed == expected
    assert rule.check(_PATH, fixed) == []
    assert textlint.fix_source(_PATH, fixed, rule_ids=_RULE_IDS) == fixed


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_autofix_preserves_multiline_context_and_line_endings(ending: str, rule: NoShellComments) -> None:
    path = Path("deploy.BASH")
    source = ending.join(
        (
            "#!/usr/bin/env bash",
            "#",
            "  #   ",
            "echo café #   ",
            "printf '%s\\n' '# literal'",
            "run #",
            "",
        )
    )
    expected = ending.join(
        (
            "#!/usr/bin/env bash",
            "",
            "",
            "echo café",
            "printf '%s\\n' '# literal'",
            "run",
            "",
        )
    )
    assert [finding.line for finding in rule.check(path, source)] == [2, 4, 6]
    fixed = textlint.fix_source(path, source, rule_ids=_RULE_IDS)
    assert fixed == expected
    assert rule.check(path, fixed) == []
    assert textlint.fix_source(path, fixed, rule_ids=_RULE_IDS) == fixed


@pytest.mark.parametrize(
    ("separator", "ending"),
    list(itertools.product(["\u2028", "\u2029", "\x85", "\f", "\v"], ["\n", "\r\n"])),
)
def test_autofix_respects_physical_lines_with_unicode_separators(
    separator: str, ending: str, rule: NoShellComments
) -> None:
    literal_line = f'printf "%s" "before{separator}after"'
    source = ending.join((literal_line, "#", f"{literal_line} #   ", ""))
    expected = ending.join((literal_line, "", literal_line, ""))
    assert [finding.line for finding in rule.check(_PATH, source)] == [2, 3]
    fixed = textlint.fix_source(_PATH, source, rule_ids=_RULE_IDS)
    assert fixed == expected
    assert rule.check(_PATH, fixed) == []
    assert textlint.fix_source(_PATH, fixed, rule_ids=_RULE_IDS) == fixed


def test_autofix_repairs_empty_comments_while_preserving_bailed_out_findings(rule: NoShellComments) -> None:
    source = (
        "# Explain setup.\n#\n# Still part of the block.\n\n#\nrun # Keep this trailing explanation.\nfinish #   \n"
    )
    expected = "# Explain setup.\n#\n# Still part of the block.\n\n\nrun # Keep this trailing explanation.\nfinish\n"
    assert [finding.line for finding in rule.check(_PATH, source)] == [1, 5, 6, 7]
    fixed = textlint.fix_source(_PATH, source, rule_ids=_RULE_IDS)
    assert fixed == expected
    assert [finding.line for finding in rule.check(_PATH, fixed)] == [1, 6]
    assert textlint.fix_source(_PATH, fixed, rule_ids=_RULE_IDS) == fixed


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("# Explain the step.\nrun\n", id="nonempty-standalone"),
        pytest.param("run # Explain the step.\n", id="nonempty-trailing"),
        pytest.param("# first\n#\n# third\nrun\n", id="mixed-block-empty-middle"),
        pytest.param("#\n# second\nrun\n", id="mixed-block-empty-start"),
        pytest.param("# first\n#\nrun\n", id="mixed-block-empty-end"),
        pytest.param("# shellcheck disable=SC2034\n#\nfoo=1\n", id="adjacent-shellcheck-directive"),
        pytest.param("# SPDX-License-Identifier: MIT\n#\nrun\n", id="adjacent-legal-header"),
        pytest.param("  #!/usr/bin/env bash\nrun\n", id="indented-shebang"),
        pytest.param("echo a \\  #\necho b\n", id="odd-backslash-escaped-space"),
        pytest.param("echo a #  \r  \n", id="bare-cr-in-empty-comment"),
        pytest.param("echo a # \v \n", id="vertical-tab-in-empty-comment"),
    ],
)
def test_autofix_bails_out_on_unsafe_findings(source: str, rule: NoShellComments) -> None:
    findings = rule.check(_PATH, source)
    assert len(findings) == 1
    assert textlint.fix_source(_PATH, source, rule_ids=_RULE_IDS) == source


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("#!/usr/bin/env bash\nrun\n", id="shebang"),
        pytest.param(
            "# SPDX-License-Identifier: MIT\n#\n# Copyright (c) 2026 Example\nrun\n",
            id="legal-header-blank-separator",
        ),
        pytest.param("# shellcheck disable=SC1091\nrun\n", id="shellcheck-directive"),
        pytest.param("# shfmt -ln=bash\nrun\n", id="shfmt-directive"),
        pytest.param("value=demo # pragma: allowlist secret\n", id="inline-allowlist-directive"),
        pytest.param("printf acme # codespell:ignore acme\n", id="inline-codespell-directive"),
        pytest.param("# sarj-noqa: SARJ325 -- Required empty divider.\n#\nrun\n", id="suppressed-standalone"),
        pytest.param("# sarj-noqa: SARJ325 -- Required trailing marker.\nrun #\n", id="suppressed-trailing"),
        pytest.param("run # sarj-noqa: SARJ325 -- Inline waiver.\n#\n#\nrun\n", id="suppressed-block-after-inline"),
    ],
)
def test_autofix_preserves_exempt_and_suppressed_comments(source: str, rule: NoShellComments) -> None:
    assert rule.check(_PATH, source) == []
    assert textlint.fix_source(_PATH, source, rule_ids=_RULE_IDS) == source


def test_autofix_bails_out_on_syntax_error() -> None:
    source = "if then\n#\n"
    assert textlint.fix_source(_PATH, source, rule_ids=_RULE_IDS) == source


def test_autofix_bails_out_on_misaligned_column() -> None:
    source = "echo café #\n"
    bad_comment = ShellComment.model_validate({"Hash": {"Line": 1, "Col": 10}, "Text": ""})

    def bad_comments(_tree: Mapping[str, JsonValue]) -> Iterator[ShellComment]:
        return iter((bad_comment,))

    assert fix_shell_comments(_PATH, source, extract_comments=bad_comments) == source


def test_autofix_bails_out_when_post_parse_ast_differs() -> None:
    source = "run #\n"
    responses = iter((parse_shell(source), parse_shell("other\n")))

    def diverging_parse(_text: str) -> Mapping[str, JsonValue]:
        return next(responses)

    assert fix_shell_comments(_PATH, source, parse=diverging_parse) == source


def test_autofix_respects_rule_selection_suffix_exclusion_and_routing(tmp_path: Path) -> None:
    source = "#\nrun #\n"
    path = tmp_path / "deploy.sh"
    path.write_text(source, encoding="utf-8")

    assert textlint.fix_source(path, source, rule_ids=[]) == source
    assert textlint.fix_source(tmp_path / "deploy.zsh", source, rule_ids=_RULE_IDS) == source
    assert str(path) in runner.group_paths([str(path)]).text

    (tmp_path / ".sarj-standards.toml").write_text('[text]\nexclude = ["deploy.sh"]\n', encoding="utf-8")
    assert textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset(_RULE_IDS)) == []
    assert textlint.fix_source(path, source, rule_ids=_RULE_IDS, root=tmp_path) == source
