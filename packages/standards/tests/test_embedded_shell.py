from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.adoption import lifecycle, manifest
from sarj_standards.libs.diagnostics import Completion, TrustMode
from sarj_standards.libs.linting import devops_source, devops_tools, embedded_shell, shell_format
from sarj_standards.libs.linting.devops_programs import execution_blocks
from sarj_standards.libs.linting.external import analyze_external
from sarj_standards.libs.rules import EvaluationCase, ExpectedOutcome, Language, RuleProblem, problem_key


if TYPE_CHECKING:
    from pathlib import Path


PROBLEM = RuleProblem(
    key=problem_key("embedded-shell-coverage"),
    summary="Executable CI shell fields need the same upstream analyzers as standalone scripts.",
    harm="Shell defects in inline CI programs evade the shared policy or receive duplicate workflow findings.",
    languages=(Language.SHELL,),
    bad_examples=("echo $value\n",),
    good_examples=('echo "$value"\n',),
    exclusions=("Non-shell interpreters", "Hadolint-owned Docker shell semantics"),
)


def _workflow(body: str, *, shell: str = "bash", style: str = "|") -> str:
    run = "".join(f"          {line}\n" for line in body.splitlines())
    return f"name: checks\n'on': push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - shell: {shell}\n        run: {style}\n{run}        name: checks\n"


def _path(root: Path, relative: str, source: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(source.encode("utf-8"))
    return path


@pytest.mark.parametrize(
    "case",
    [
        EvaluationCase("unquoted-variable", Language.SHELL, "echo $value\n", ExpectedOutcome.MATCH),
        EvaluationCase("quoted-variable", Language.SHELL, 'echo "$value"\n'),
        EvaluationCase("comment-only", Language.SHELL, "# echo $value\ntrue\n"),
    ],
    ids=("unquoted-variable", "quoted-variable", "comment-only"),
)
def test_labeled_workflow_shellcheck_cases_map_to_authored_source(tmp_path: Path, case: EvaluationCase) -> None:
    assert case.language in PROBLEM.languages
    path = _path(tmp_path, ".github/workflows/checks.yml", _workflow(case.source))
    [report] = embedded_shell.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"shellcheck"}))
    assert report.completion is Completion.COMPLETE
    findings = [item for item in report.diagnostics if item.rule_id == "SC2086"]
    assert bool(findings) == (case.expected is ExpectedOutcome.MATCH)
    if findings:
        [finding] = findings
        assert finding.location.path == ".github/workflows/checks.yml"
        assert finding.location.region is not None
        assert finding.location.region.start.line == 8
        assert finding.location.region.start.character == 15
        assert finding.location.region.start.byte_offset == path.read_bytes().index(b"$value")


@pytest.mark.parametrize("style", ["|", "|-", "|+", "|2-"])
def test_literal_yaml_fixes_converge_and_preserve_execution(tmp_path: Path, style: str) -> None:
    body = "if true; then\necho ok\nfi\ncat <<'DATA'\n  literal $value\nDATA\n"
    source = _workflow(body, style=style)
    path = _path(tmp_path, ".github/workflows/checks.yml", source)
    before = execution_blocks(path.relative_to(tmp_path).as_posix(), source)
    [report] = embedded_shell.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"shfmt"}))
    assert report.completion is Completion.COMPLETE
    assert report.diagnostics
    assert shell_format.fix_sources(tmp_path, (str(path),)) == 0
    updated = path.read_text()
    assert f"run: {style}\n" in updated
    assert "            echo ok\n" in updated
    assert "            literal $value\n" in updated
    assert "        name: checks\n" in updated
    assert shell_format.fix_sources(tmp_path, (str(path),)) == 0
    assert path.read_text() == updated
    after = execution_blocks(path.relative_to(tmp_path).as_posix(), updated)
    assert len(after) == len(before)
    assert after[0].source.endswith("  literal $value\nDATA" + ("\n" if style in {"|", "|+"} else ""))


def test_crlf_yaml_and_non_ascii_positions(tmp_path: Path) -> None:
    source = (
        _workflow('echo "😀" $first\nif true; then\necho ok\nfi\n')
        + '      - shell: bash\n        run: |\n          echo "é" $second\n'
    ).replace("\n", "\r\n")
    path = _path(tmp_path, ".github/workflows/checks.yml", source)
    [report] = embedded_shell.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"shellcheck"}))
    findings = [item for item in report.diagnostics if item.rule_id == "SC2086"]
    assert len(findings) == 2
    raw = path.read_bytes()
    for finding, variable, character in zip(findings, (b"$first", b"$second"), (20, 19), strict=True):
        assert finding.location.region is not None
        region = finding.location.region
        assert region.start.byte_offset == raw.index(variable)
        assert region.end.byte_offset == raw.index(variable) + len(variable)
        assert region.start.character == character
    assert shell_format.fix_sources(tmp_path, (str(path),)) == 0
    assert b"\r\n            echo ok\r\n" in path.read_bytes()
    assert b"\n" not in path.read_bytes().replace(b"\r\n", b"")


@pytest.mark.parametrize("form", ["template", "folded", "alias", "parent-alias", "argv"])
def test_check_only_forms_never_rewrite_the_owner(tmp_path: Path, form: str) -> None:
    relative = ".github/workflows/checks.yml"
    source = _workflow("if true; then\necho ok\nfi\n")
    match form:
        case "template":
            source = _workflow('if true; then\necho "${{ github.ref }}"\nfi\n')
        case "folded":
            source = _workflow("if true; then\necho ok; fi\n", style=">-")
        case "alias":
            source = source.replace("run: |", "run: &program |") + "      - shell: bash\n        run: *program\n"
        case "parent-alias":
            source = source.replace("- shell: bash", "- &step\n        shell: bash") + "      - *step\n"
        case "argv":
            relative = "cloudbuild.yaml"
            source = "steps:\n  - name: bash\n    entrypoint: bash\n    args: ['-c', 'if true; then echo ok; fi']\n"
        case _:
            pass
    path = _path(tmp_path, relative, source)
    reports = embedded_shell.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"shfmt"}))
    assert reports
    assert all(item.completion is Completion.COMPLETE for item in reports)
    assert all("manually" in item.help for report in reports for item in report.diagnostics if item.help)
    assert shell_format.fix_sources(tmp_path, (str(path),)) == 0
    assert path.read_text() == source


@pytest.mark.parametrize(
    ("shell", "expected"),
    [
        pytest.param("python", False, id="python-default"),
        pytest.param("bash -e {0}", True, id="custom-bash"),
        pytest.param("pwsh", False, id="powershell"),
    ],
)
def test_inherited_shell_and_custom_argv_choose_actual_language(tmp_path: Path, shell: str, *, expected: bool) -> None:
    source = _workflow("echo $value\n").replace("      - shell: bash\n", "      - id: check\n")
    source = source.replace("jobs:\n", f"defaults:\n  run:\n    shell: {shell}\njobs:\n")
    path = _path(tmp_path, ".github/workflows/checks.yml", source)
    reports = embedded_shell.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"shellcheck"}))
    assert bool(reports) is expected
    assert all(item.completion is Completion.COMPLETE for item in reports)


@pytest.mark.parametrize("shebang", ["#!/usr/bin/env python3", "#!/bin/sh", "#!/usr/bin/env -S zsh -e"])
def test_cloudbuild_script_shebang_controls_native_coverage(tmp_path: Path, shebang: str) -> None:
    path = _path(
        tmp_path, "cloudbuild.yml", f"steps:\n  - name: image\n    script: |\n      {shebang}\n      echo $value\n"
    )
    reports = embedded_shell.analyze_sources(
        root=tmp_path, paths=(str(path),), selected=frozenset({"shellcheck", "shfmt"})
    )
    if "python" in shebang:
        assert reports == ()
    elif "zsh" in shebang:
        assert next(item for item in reports if item.name == "shellcheck").completion is Completion.FAILED
        assert next(item for item in reports if item.name == "shfmt").completion is Completion.COMPLETE
    else:
        assert next(item for item in reports if item.name == "shellcheck").diagnostics


ARGV_PROBLEM = RuleProblem(
    key=problem_key("embedded-shell-unproven-argv"),
    summary="Unproven supported-shell argv must produce a visible coverage failure.",
    harm="Skipping unknown shell invocations presents incomplete analysis as clean coverage.",
    languages=(Language.SHELL,),
    bad_examples=("bash -Z -c 'printf unsafe'", "bash -c"),
    good_examples=("bash -c 'printf safe'", "python3 -c 'print(1)'"),
)


@pytest.mark.parametrize(
    ("argv", "completion"),
    [
        pytest.param('[bash, -Z, -c, "printf unsafe"]', Completion.FAILED, id="unknown-short-option"),
        pytest.param('[bash, --invented, -c, "printf unsafe"]', Completion.FAILED, id="unknown-long-option"),
        pytest.param('[bash, -o, invented, -c, "printf unsafe"]', Completion.FAILED, id="unknown-named-option"),
        pytest.param("[bash, -c]", Completion.FAILED, id="missing-command-payload"),
        pytest.param('[bash, -c, "printf safe"]', Completion.COMPLETE, id="valid-inline-shell"),
        pytest.param("[bash, scripts/check.sh]", None, id="external-script"),
        pytest.param('[python3, -c, "print(1)"]', None, id="foreign-interpreter"),
        pytest.param('[bash, --help, -c, "printf unused"]', None, id="terminating-option"),
    ],
)
def test_labeled_known_shell_argv_cannot_disappear_from_coverage(
    tmp_path: Path, argv: str, completion: Completion | None
) -> None:
    case = EvaluationCase("shell-argv", Language.SHELL, argv)
    assert case.language in ARGV_PROBLEM.languages
    path = _path(tmp_path, "compose.yaml", f"services:\n  app:\n    image: fixture\n    command: {case.source}\n")
    reports = embedded_shell.analyze_sources(
        root=tmp_path, paths=(str(path),), selected=frozenset({"shellcheck", "shfmt"})
    )
    if completion is None:
        assert reports == ()
    else:
        assert {report.name for report in reports} == {"shellcheck", "shfmt"}
        assert all(report.completion is completion for report in reports)
        assert all(not report.diagnostics for report in reports)


def test_make_mise_composite_and_shell_argv_share_shellcheck(tmp_path: Path) -> None:
    sources = {
        "Makefile": "check:\n\techo $$value\n",
        "mise.toml": '[tasks.check]\nrun = "echo $value"\n',
        "action.yml": "name: check\nruns:\n  using: composite\n  steps:\n    - shell: bash\n      run: echo $value\n",
        "cloudbuild.yaml": "steps:\n  - name: image\n    entrypoint: bash\n    args: ['-c', 'echo $$value']\n",
    }
    paths = tuple(str(_path(tmp_path, name, source)) for name, source in sources.items())
    reports = embedded_shell.analyze_sources(root=tmp_path, paths=paths, selected=frozenset({"shellcheck"}))
    assert len(reports) == len(sources)
    assert all(item.completion is Completion.COMPLETE for item in reports)
    assert all(any(finding.rule_id == "SC2086" for finding in item.diagnostics) for item in reports)


@pytest.mark.parametrize(
    ("recipe", "oneshell", "expected"),
    [
        pytest.param("printf ok $(EXTRA)\n", False, False, id="empty-optional-argument"),
        pytest.param("printf ok $(EXTRA) \n", False, True, id="authored-trailing-space"),
        pytest.param("printf  ok $(EXTRA)\n", False, True, id="other-formatting-difference"),
        pytest.param("printf ok\n\tprintf done $(EXTRA)\n", True, True, id="multiline-projection"),
        pytest.param("printf '%s' 'literal ' $(EXTRA)\n", False, False, id="quoted-space"),
        pytest.param("printf '%s' literal\\  $(EXTRA)\n", False, False, id="escaped-space"),
        pytest.param("printf '%s' 'literal ' $(EXTRA) \n", False, True, id="quoted-and-authored-trailing-space"),
        pytest.param("printf '%s' 'line\u2028text' $(EXTRA) \n", False, True, id="unicode-line-separator"),
    ],
)
def test_make_formatting_distinguishes_projected_and_authored_suffixes(
    tmp_path: Path, recipe: str, *, oneshell: bool, expected: bool
) -> None:
    source = "EXTRA ?=\n" + (".ONESHELL:\n" if oneshell else "") + f"all:\n\t{recipe}"
    path = _path(tmp_path, "Makefile", source)
    [report] = embedded_shell.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"shfmt"}))
    assert report.completion is Completion.COMPLETE
    assert bool(report.diagnostics) is expected
    assert all(finding.rule_id == "format" for finding in report.diagnostics)
    assert shell_format.fix_sources(tmp_path, (str(path),)) == 0
    assert path.read_text() == source


def test_standalone_shell_keeps_authored_trailing_whitespace_diagnostic(tmp_path: Path) -> None:
    path = _path(tmp_path, "example.sh", "#!/bin/sh\nprintf ok \n")
    [report] = shell_format.analyze_sources(root=tmp_path, paths=(str(path),))
    assert report.completion is Completion.COMPLETE
    assert [finding.rule_id for finding in report.diagnostics] == ["format"]


def test_non_execution_data_and_docker_semantics_do_not_duplicate_shellcheck(tmp_path: Path) -> None:
    sources = {
        "settings.yaml": "note: 'echo $value'\n",
        "Dockerfile": "FROM alpine\nRUN echo $value\n",
        "cloudbuild.yaml": "steps:\n  - name: image\n    entrypoint: echo\n    args: ['$value']\n",
    }
    paths = tuple(str(_path(tmp_path, name, source)) for name, source in sources.items())
    assert embedded_shell.analyze_sources(root=tmp_path, paths=paths, selected=frozenset({"shellcheck"})) == ()


def test_malformed_block_prevents_standalone_and_yaml_partial_fixes(tmp_path: Path) -> None:
    shell = _path(tmp_path, "a.sh", "#!/bin/bash\nif true; then\necho ok\nfi\n")
    config = _path(tmp_path, ".github/workflows/checks.yml", _workflow("if true; then\n"))
    original = shell.read_bytes()
    [report] = embedded_shell.analyze_sources(root=tmp_path, paths=(str(config),), selected=frozenset({"shfmt"}))
    assert report.completion is Completion.FAILED
    assert shell_format.fix_sources(tmp_path, (str(shell), str(config))) == 2
    assert shell.read_bytes() == original


@pytest.mark.parametrize("body", ["if true; then\necho ok\nfi\n", "if true; then\n"])
def test_literal_formatting_obeys_scoped_manifest_exclusion(tmp_path: Path, body: str) -> None:
    path = _path(tmp_path, ".github/workflows/checks.yml", _workflow(body))
    before = path.read_bytes()
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=(),
        python_dest=".",
        typescript_dest=".",
        exclusion_overrides=(manifest.ExclusionOverride((".github/**",), ("shfmt:format",), "fixture"),),
    )
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render())
    assert embedded_shell.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"shfmt"})) == ()
    assert shell_format.fix_sources(tmp_path, (str(path),)) == 0
    assert path.read_bytes() == before


def test_actionlint_disables_builtin_shellcheck_only_with_shared_coverage(tmp_path: Path) -> None:
    source = _workflow("echo $value\n")
    path = _path(tmp_path, ".github/workflows/checks.yml", source)
    reports = analyze_external(
        (str(path),), root=tmp_path, trust=TrustMode.SAFE, capabilities=frozenset({"actionlint", "shellcheck"})
    )
    assert any(item.name == "shellcheck" and item.diagnostics for item in reports)
    assert not any(
        item.source == "actionlint" and "SC2086" in item.message for report in reports for item in report.diagnostics
    )
    [legacy] = devops_source.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"actionlint"}))
    assert any("SC2086" in item.message for item in legacy.diagnostics)
    commands = lifecycle.selected_format_commands(tmp_path, (str(path),))
    assert any(item.label == "Shell format" for item in commands)


@pytest.mark.parametrize(
    ("shell", "completion"),
    [
        pytest.param("env bash -e {0}", Completion.COMPLETE, id="env-wrapper"),
        pytest.param("bash --invented {0}", Completion.FAILED, id="unproven-shell-option"),
        pytest.param("bash -e", Completion.FAILED, id="missing-script-placeholder"),
        pytest.param("bash -c {0}", Completion.FAILED, id="command-template-does-not-execute-script"),
    ],
)
def test_custom_interpreter_flags_use_shared_argv_grammar(tmp_path: Path, shell: str, completion: Completion) -> None:
    path = _path(tmp_path, ".github/workflows/checks.yml", _workflow("echo $value\n", shell=shell))
    [report] = embedded_shell.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"shellcheck"}))
    assert report.completion is completion


def test_windows_default_does_not_get_bash_analysis(tmp_path: Path) -> None:
    source = _workflow("Write-Host hello\n").replace("runs-on: ubuntu-latest", "runs-on: windows-latest")
    source = source.replace("      - shell: bash\n", "      - id: check\n")
    path = _path(tmp_path, ".github/workflows/checks.yml", source)
    assert (
        embedded_shell.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"shellcheck", "shfmt"}))
        == ()
    )


def test_make_shell_file_operand_is_not_an_inline_command(tmp_path: Path) -> None:
    path = _path(tmp_path, "Makefile", "SHELL := /bin/sh\n.SHELLFLAGS := -e\nall:\n\techo $$value\n")
    [report] = embedded_shell.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"shellcheck"}))
    assert report.completion is Completion.FAILED
    assert not report.diagnostics


def test_cloudbuild_shebang_flags_preserve_script_coverage_and_literal_fixes(tmp_path: Path) -> None:
    path = _path(
        tmp_path,
        "cloudbuild.yaml",
        "steps:\n  - name: bash\n    script: |\n      #!/usr/bin/env -S bash -e\n      if true; then\n      echo $value\n      fi\n",
    )
    reports = embedded_shell.analyze_sources(
        root=tmp_path, paths=(str(path),), selected=frozenset({"shellcheck", "shfmt"})
    )
    assert all(report.completion is Completion.COMPLETE for report in reports)
    assert any(item.rule_id == "SC2086" for report in reports for item in report.diagnostics)
    assert shell_format.fix_sources(tmp_path, (str(path),)) == 0
    assert "        echo $value\n" in path.read_text()


def test_shell_syntax_eof_position_stays_within_the_literal(tmp_path: Path) -> None:
    path = _path(tmp_path, ".github/workflows/checks.yml", _workflow("if true; then\n"))
    [report] = embedded_shell.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"shellcheck"}))
    assert report.completion is Completion.COMPLETE
    [finding] = [item for item in report.diagnostics if item.rule_id == "SC1072"]
    assert finding.location.region is not None
    assert finding.location.region.start.byte_offset == path.read_bytes().index(b"        name: checks")


def test_projected_shell_analysis_accepts_a_root_directory_alias(tmp_path: Path) -> None:
    target = tmp_path / "checkout"
    target.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(target, target_is_directory=True)
    path = _path(alias, ".github/workflows/checks.yml", _workflow("echo $value\n"))
    [report] = embedded_shell.analyze_sources(root=alias, paths=(str(path),), selected=frozenset({"shellcheck"}))
    assert report.completion is Completion.COMPLETE
    assert any(
        item.rule_id == "SC2086" and item.location.path == ".github/workflows/checks.yml" for item in report.diagnostics
    )


def _attested(root: Path, calls: list[str], *, failing: str | None = None) -> embedded_shell.AttestedExecutables:
    def resolve(name: str) -> Path:
        calls.append(name)
        if name == failing:
            message = f"{name} 0.0.0 is installed; exact version is required"
            raise devops_tools.NativeToolError(message)
        executable = devops_tools.checked_tool(name, root=root).executable
        assert executable is not None
        return executable

    return embedded_shell.AttestedExecutables(resolve)


def test_concurrent_files_keep_sorted_report_order_and_attest_each_tool_once(tmp_path: Path) -> None:
    names = [f".github/workflows/check-{index:02}.yml" for index in range(12)]
    paths = [str(_path(tmp_path, name, _workflow("echo $value\n"))) for name in reversed(names)]
    calls: list[str] = []
    reports = embedded_shell.analyze_sources(
        root=tmp_path,
        paths=paths,
        selected=frozenset({"shellcheck", "shfmt"}),
        executables=_attested(tmp_path, calls),
    )
    assert sorted(calls) == ["shellcheck", "shfmt"]
    shellcheck = [report for report in reports if report.name == "shellcheck"]
    assert [report.diagnostics[0].location.path for report in shellcheck] == names
    assert [report.name for report in reports] == ["shellcheck", "shfmt"] * len(names)


def test_concurrent_attestation_failure_reports_every_file(tmp_path: Path) -> None:
    paths = [str(_path(tmp_path, f".github/workflows/check-{index}.yml", _workflow("echo ok\n"))) for index in range(6)]
    calls: list[str] = []
    reports = embedded_shell.analyze_sources(
        root=tmp_path,
        paths=paths,
        selected=frozenset({"shellcheck", "shfmt"}),
        executables=_attested(tmp_path, calls, failing="shfmt"),
    )
    assert calls.count("shellcheck") == 1
    assert calls.count("shfmt") == len(paths)
    assert [report.completion for report in reports if report.name == "shellcheck"] == [Completion.COMPLETE] * 6
    failed = [report for report in reports if report.name == "shfmt"]
    assert [report.completion for report in failed] == [Completion.FAILED] * 6
    assert all("exact version is required" in report.issues[0].message for report in failed)


@pytest.mark.parametrize(
    ("run", "expected"),
    [
        pytest.param("RUN apk add curl \\\n    && echo ok\n", False, id="continuation-spacing"),
        pytest.param("RUN if [ -f x ];then \\\n    echo ok; fi\n", True, id="authored-formatting"),
    ],
)
def test_docker_continuations_report_only_authored_formatting(tmp_path: Path, run: str, *, expected: bool) -> None:
    path = _path(tmp_path, "Dockerfile", f"FROM alpine\n{run}")
    [report] = embedded_shell.analyze_sources(root=tmp_path, paths=(str(path),), selected=frozenset({"shfmt"}))
    assert report.completion is Completion.COMPLETE
    assert [
        (item.location.region.start.line, item.location.region.end.line)
        for item in report.diagnostics
        if item.location.region
    ] == ([(1, 2)] if expected else [])
