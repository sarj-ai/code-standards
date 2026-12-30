from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.libs.diagnostics import Completion, Severity, TrustMode
from sarj_standards.libs.linting.devops_tools import checked_tool, invoke
from sarj_standards.libs.linting.external import analyze_external, parse_shellcheck
from sarj_standards.libs.repository import shell_checks
from sarj_standards.libs.rules import EvaluationCase, ExpectedOutcome, Language, RuleProblem, problem_key


if TYPE_CHECKING:
    from pathlib import Path


PROBLEM = RuleProblem(
    key=problem_key("shell-suppressed-errexit"),
    summary="Bash silently ignores errexit in some function-call contexts.",
    harm="CI scripts can continue after failures in conditional functions or command substitutions.",
    languages=(Language.SHELL,),
    bad_examples=("set -e\nf() { false; echo continued; }\nif f; then :; fi\n",),
    good_examples=("set -e\nf() { false || return; echo continued; }\nf\n",),
    exclusions=("Intentional predicate functions require human review",),
)


@pytest.mark.parametrize(
    ("case", "rule"),
    [
        pytest.param(
            EvaluationCase(
                "conditional-call",
                Language.SHELL,
                "set -e\nf() { false; echo continued; }\nif f; then :; fi\n",
                ExpectedOutcome.MATCH,
            ),
            "SC2310",
            id="conditional-call",
        ),
        pytest.param(
            EvaluationCase(
                "substitution-call",
                Language.SHELL,
                'set -e\nf() { false; echo continued; }\nvalue=$(f)\nprintf "%s\\n" "$value"\n',
                ExpectedOutcome.MATCH,
            ),
            "SC2311",
            id="substitution-call",
        ),
        pytest.param(
            EvaluationCase(
                "direct-checked-call", Language.SHELL, "set -e\nf() { false || return; echo continued; }\nf\n"
            ),
            "SC2310",
            id="direct-checked-call",
        ),
        pytest.param(
            EvaluationCase("no-errexit", Language.SHELL, "f() { false; echo continued; }\nif f; then :; fi\n"),
            "SC2310",
            id="no-errexit",
        ),
        pytest.param(
            EvaluationCase(
                "intentional-predicate-review",
                Language.SHELL,
                "set -e\npredicate() { test -f optional; }\nif predicate; then :; fi\n",
                ExpectedOutcome.MATCH,
            ),
            "SC2310",
            id="intentional-predicate-review",
        ),
        pytest.param(
            EvaluationCase(
                "inline-suppression",
                Language.SHELL,
                "set -e\nf() { false; echo continued; }\n# shellcheck disable=SC2310\nif f; then :; fi\n",
            ),
            "SC2310",
            id="inline-suppression",
        ),
        pytest.param(
            EvaluationCase("comment-data", Language.SHELL, "set -e\n# if f; then :; fi\nprintf '%s\\n' 'value=$(f)'\n"),
            "SC2311",
            id="comment-data",
        ),
    ],
)
def test_labeled_suppressed_errexit_findings_are_warnings(tmp_path: Path, case: EvaluationCase, rule: str) -> None:
    assert case.language in PROBLEM.languages
    path = tmp_path / "job.bash"
    path.write_text("#!/bin/bash\n" + case.source)
    [report] = analyze_external(
        (str(path),), root=tmp_path, trust=TrustMode.SAFE, capabilities=frozenset({"shellcheck"})
    )
    assert report.completion is Completion.COMPLETE
    findings = [item for item in report.diagnostics if item.rule_id == rule]
    assert bool(findings) == (case.expected is ExpectedOutcome.MATCH)
    assert all(item.severity is Severity.WARNING for item in findings)


@pytest.mark.parametrize(
    ("relative", "prefix", "expected"),
    [
        pytest.param(".github/workflows/warnings.yml", "", True, id="actions-implied-errexit"),
        pytest.param("cloudbuild.yaml", "#!/usr/bin/env -S bash -e\n", True, id="cloudbuild-shebang-errexit"),
        pytest.param("cloudbuild.yaml", "#!/bin/bash\n", False, id="cloudbuild-without-errexit"),
    ],
)
def test_embedded_warning_coverage_follows_runtime_errexit(
    tmp_path: Path, relative: str, prefix: str, *, expected: bool
) -> None:
    program = prefix + "f() { false; echo continued; }\nif f; then :; fi\n"
    if relative.startswith(".github/"):
        source = "name: checks\n'on': push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - shell: bash\n        run: |\n"
        indentation = "          "
    else:
        source = "steps:\n  - name: bash\n    script: |\n"
        indentation = "      "
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source + "".join(indentation + line + "\n" for line in program.splitlines()))
    [report] = analyze_external(
        (str(path),), root=tmp_path, trust=TrustMode.SAFE, capabilities=frozenset({"shellcheck"})
    )
    assert report.completion is Completion.COMPLETE
    findings = [item for item in report.diagnostics if item.rule_id == "SC2310"]
    assert bool(findings) is expected
    assert all(item.severity is Severity.WARNING and item.location.path == relative for item in findings)
    for finding in findings:
        assert finding.location.region is not None
        offset = finding.location.region.start.byte_offset
        assert offset is not None
        assert path.read_bytes()[offset : offset + 1] == b"f"


@pytest.mark.parametrize(
    ("source", "status", "rule"),
    [
        pytest.param(
            "set -e\nf() { false; echo continued; }\nif f; then :; fi\n", 0, "SC2310", id="new-warning-nonblocking"
        ),
        pytest.param('set -e\nprintf "%s\\n" "$(false)"\n', 1, "SC2312", id="existing-masked-return-gate"),
        pytest.param("echo $1\n", 1, "SC2086", id="existing-word-splitting-gate"),
    ],
)
def test_native_repository_gate_keeps_new_review_rules_nonblocking(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], source: str, status: int, rule: str
) -> None:
    scripts = tmp_path / ".github/scripts"
    scripts.mkdir(parents=True)
    (scripts / "job.sh").write_text(f"#!/bin/bash\n{source}")
    assert shell_checks.check(tmp_path, tool="shellcheck") == status
    output = capsys.readouterr().out
    assert ".github/scripts/job.sh:" in output
    assert f"{'error' if status else 'warning'} {rule}" in output


@pytest.mark.parametrize(
    ("source", "status", "rules"),
    [
        pytest.param(
            "set -e\nf() { false; echo continued; }\nif f; then :; fi\n",
            0,
            frozenset[str](),
            id="conditional-call-advisory",
        ),
        pytest.param(
            'set -e\nf() { false; echo continued; }\nvalue=$(f)\nprintf "%s\\n" "$value"\n',
            0,
            frozenset[str](),
            id="substitution-call-advisory",
        ),
        pytest.param(
            'set -e\nprintf "%s\\n" "$(false)"\n',
            1,
            frozenset({"SC2312"}),
            id="masked-return-still-blocks",
        ),
        pytest.param("echo $1\n", 1, frozenset({"SC2086"}), id="word-splitting-still-blocks"),
    ],
)
def test_direct_native_config_preserves_advisory_exit_behavior(
    tmp_path: Path, source: str, status: int, rules: frozenset[str]
) -> None:
    config = tmp_path / ".shellcheckrc"
    config.write_bytes((CONFIGS_DIR / "shellcheck.strict.rc").read_bytes())
    script = tmp_path / "job.sh"
    script.write_text(f"#!/bin/bash\n{source}")
    output = invoke(
        checked_tool("shellcheck", root=tmp_path),
        ("--rcfile", str(config), "--format=json1", str(script)),
        root=tmp_path,
    )
    assert output.returncode == status
    assert frozenset(item.rule_id for item in parse_shellcheck(output.stdout, root=tmp_path)) == rules


@pytest.mark.parametrize(
    ("condition", "calls"),
    [
        pytest.param("if ! f; then :; fi", 1, id="negated-if"),
        pytest.param('until value=$(f) && [ "$value" = x ]; do :; done', 1, id="until-and-list"),
        pytest.param("if ! f && ! f; then :; fi", 2, id="separate-calls-stay-separate"),
    ],
)
def test_one_suppressed_errexit_finding_per_call_site(tmp_path: Path, condition: str, calls: int) -> None:
    path = tmp_path / "job.bash"
    path.write_text(f"#!/bin/bash\nset -e\nf() {{ false; echo x; }}\n{condition}\n")
    [report] = analyze_external(
        (str(path),), root=tmp_path, trust=TrustMode.SAFE, capabilities=frozenset({"shellcheck"})
    )
    assert report.completion is Completion.COMPLETE
    findings = [item for item in report.diagnostics if item.rule_id == "SC2310"]
    assert len(findings) == calls
    assert len({item.location for item in findings}) == calls


@pytest.mark.parametrize("relative", ["job.bash", "Makefile"])
@pytest.mark.parametrize(
    ("command", "reported"),
    [
        pytest.param("gcloud compute ssh vm --command='echo $HOME'", False, id="remote-shell"),
        pytest.param("gcloud compute ssh vm --command 'echo $HOME'", False, id="remote-shell-separate-word"),
        pytest.param("gh api user --jq '.id as $id | $id'", False, id="jq-program"),
        pytest.param("curl --data='$HOME' localhost", True, id="data-option"),
        pytest.param("tool --no-command='$HOME'", True, id="longer-option"),
        pytest.param("echo --command=x '$HOME'", True, id="later-argument"),
    ],
)
def test_single_quoted_programs_for_another_interpreter_are_not_missing_expansions(
    tmp_path: Path, relative: str, command: str, reported: bool
) -> None:
    path = tmp_path / relative
    path.write_text(
        f"#!/bin/bash\n{command}\n" if relative == "job.bash" else f"run:\n\t{command.replace('$', '$$')}\n"
    )
    [report] = analyze_external(
        (str(path),), root=tmp_path, trust=TrustMode.SAFE, capabilities=frozenset({"shellcheck"})
    )
    assert report.completion is Completion.COMPLETE
    assert ("SC2016" in {item.rule_id for item in report.diagnostics}) is reported


def test_single_quoted_command_on_the_line_after_an_option_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "job.bash"
    path.write_text("#!/bin/bash\ntool --command=\n'echo $HOME'\n")
    [report] = analyze_external(
        (str(path),), root=tmp_path, trust=TrustMode.SAFE, capabilities=frozenset({"shellcheck"})
    )
    assert report.completion is Completion.COMPLETE
    assert "SC2016" in {item.rule_id for item in report.diagnostics}


@pytest.mark.parametrize("relative", ["job.bash", "compose.yaml"])
@pytest.mark.parametrize(
    ("command", "reported"),
    [
        pytest.param("printf '%s\\n' '#!/bin/sh' 'exec 2>&1' \\\n  'echo \"$1\"' >tick", False, id="script-lines"),
        pytest.param("printf '%s\\n' '# heading' 'echo \"$1\"' >notes", True, id="no-shebang"),
        pytest.param("printf '%s\\n' '#!/bin/sh' >tick; echo '$HOME'", True, id="next-command"),
        pytest.param("printf '%s\\n' '#!/bin/sh'\n'$HOME/bin/tick' now", True, id="next-line"),
        pytest.param("grep -q '#!/bin/sh' '$HOME/tick'", True, id="shebang-search"),
        pytest.param("grep printf '%s' '#!/bin/sh' '$HOME/tick'", True, id="printf-argument"),
        pytest.param("command grep -F printf '%s' '#!/bin/sh' '$HOME/tick'", True, id="wrapped-search"),
        pytest.param("grep \\\n  printf '%s' '#!/bin/sh' '$HOME/tick'", True, id="continued-argument"),
        pytest.param("# printf '%s' '#!/bin/sh' \\\n'$HOME/tick'", True, id="comment-before-command"),
        pytest.param("true && command printf '%s\\n' '#!/bin/sh' 'echo $1' >tick", False, id="command-printf"),
        pytest.param("builtin printf '%s\\n' '#!/bin/sh' 'echo $1' >tick", False, id="builtin-printf"),
        pytest.param("builtin -- printf '%s\\n' '#!/bin/sh' 'echo $1' >tick", False, id="builtin-end-options"),
        pytest.param("'command' printf '%s\\n' '#!/bin/sh' 'echo $1' >tick", False, id="quoted-command"),
        pytest.param("env '-i' printf '%s\\n' '#!/bin/sh' 'echo $1' >tick", False, id="quoted-option"),
        pytest.param("/bin/busybox printf '%s\\n' '#!/bin/sh' 'echo $1' >tick", False, id="busybox-applet"),
        pytest.param("nice -n 5 printf '%s\\n' '#!/bin/sh' 'echo $1' >tick", False, id="nice-printf"),
        pytest.param("/bin/fgrep printf '%s' '#!/bin/sh' '$HOME/tick'", True, id="fgrep-argument"),
        pytest.param("env LC_ALL=\"C\" printf '%s\\n' '#!/bin/sh' 'echo $1' >tick", False, id="env-printf"),
        pytest.param(
            "env TOOL=$(which grep 2>/dev/null) printf '%s\\n' '#!/bin/sh' 'echo $1' >tick",
            False,
            id="grep-in-env-value",
        ),
        pytest.param("my-printf '%s\\n' '#!/bin/sh' '$HOME/tick'", True, id="longer-command-name"),
    ],
)
def test_single_quoted_lines_of_a_written_script_are_not_missing_expansions(
    tmp_path: Path, relative: str, command: str, reported: bool
) -> None:
    path = tmp_path / relative
    block = command.replace("$", "$$").replace("\n", "\n        ")
    path.write_text(
        f"#!/bin/bash\n{command}\n"
        if relative == "job.bash"
        else f"services:\n  job:\n    image: busybox\n    entrypoint: [/bin/sh, -ec]\n    command:\n      - |\n        {block}\n"
    )
    [report] = analyze_external(
        (str(path),), root=tmp_path, trust=TrustMode.SAFE, capabilities=frozenset({"shellcheck"})
    )
    assert report.completion is Completion.COMPLETE
    assert ("SC2016" in {item.rule_id for item in report.diagnostics}) is reported


@pytest.mark.parametrize(
    ("name", "value", "reported"),
    [
        pytest.param("job.sh.tftpl", "http://${address}:${port}", False, id="interpolations"),
        pytest.param("job.sh.tftpl", "$${HOME}", True, id="escaped-interpolation"),
        pytest.param("job.sh.tftpl", "${address} $HOME", True, id="mixed-with-variable"),
        pytest.param("job.sh.tftpl", "${address} $1", True, id="mixed-with-argument"),
        pytest.param("job.sh.tftpl", "${address} $(id)", True, id="mixed-with-command"),
        pytest.param("job.sh.tftpl", "${address} `id`", True, id="mixed-with-backticks"),
        pytest.param("job.sh", "${address}", True, id="plain-shell"),
    ],
)
def test_single_quoted_terraform_interpolation_is_not_a_missing_expansion(
    tmp_path: Path, name: str, value: str, reported: bool
) -> None:
    path = tmp_path / name
    path.write_text(f"#!/bin/sh\nexport ADDRESS='{value}'\n")
    [report] = analyze_external(
        (str(path),), root=tmp_path, trust=TrustMode.SAFE, capabilities=frozenset({"shellcheck"})
    )
    assert report.completion is Completion.COMPLETE
    assert ("SC2016" in {item.rule_id for item in report.diagnostics}) is reported


@pytest.mark.parametrize(
    ("name", "source", "references"),
    [
        pytest.param("job.sh", 'echo "${project}"', ["${project}"], id="ordinary-shell"),
        pytest.param("job.sh.tftpl", 'URI=${bundle_uri}\necho "$URI" "${project}"', [], id="terraform-inputs"),
        pytest.param("job.sh.tftpl", 'echo "🌐 ${host}:$host"', ["$host"], id="same-name-in-both-languages"),
        pytest.param("job.sh.tftpl", 'echo "$${missing}"', ["${missing}"], id="escaped-interpolation"),
        pytest.param("job.sh.tftpl", 'echo "$${name:-fallback}"', [], id="shell-default"),
        pytest.param("job.sh.tftpl", r'echo "\$${literal}"', [], id="quoted-dollar"),
        pytest.param("job.sh.tftpl", 'echo "$real" "$${missing"', ["$real"], id="malformed-expansion"),
        pytest.param("job.sh.tftpl", 'echo "$prefix${name}"', ["$prefix"], id="adjacent-variable"),
        pytest.param("job.sh.tftpl", "echo '$${missing}'", [], id="single-quoted-shell-literal"),
        pytest.param("job.sh.tftpl", '# shellcheck disable=SC2154\necho "$${missing}"', [], id="native-directive"),
    ],
)
def test_unassigned_references_belong_to_the_rendered_shell(
    tmp_path: Path, name: str, source: str, references: list[str]
) -> None:
    path = tmp_path / name
    path.write_text(f"#!/bin/sh\n{source}\n")
    [report] = analyze_external(
        (str(path),), root=tmp_path, trust=TrustMode.SAFE, capabilities=frozenset({"shellcheck"})
    )
    assert report.completion is Completion.COMPLETE
    findings = [item for item in report.diagnostics if item.rule_id == "SC2154"]
    assert all(item.severity is Severity.ERROR and item.location.path == name for item in findings)
    data = path.read_bytes()
    assert [
        data[region.start.byte_offset : region.end.byte_offset].decode()
        for item in findings
        if (region := item.location.region) is not None
    ] == references
