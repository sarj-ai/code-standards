from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.diagnostics import Completion, Severity
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting.devops_source import (
    analyze_sources,
    parse_actionlint,
    parse_hadolint,
    parse_terraform,
    parse_tflint,
)
from sarj_standards.libs.linting.external import ProcessOutput
from tests.process_fakes import FakeProcessExecutor


if TYPE_CHECKING:
    from collections.abc import Sequence


def _file(root: Path, name: str, source: str = "example\n") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)
    return path


def test_actionlint_clean_empty_protocol(tmp_path: Path) -> None:
    _file(tmp_path, ".github/workflows/test.yml")
    calls: list[tuple[str, ...]] = []

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        calls.append(tuple(argv))
        return ProcessOutput(
            0, "version: 0.12.0" if argv[0] == "shellcheck" else "1.7.12" if "-version" in argv else "", ""
        )

    reports = analyze_sources(
        root=tmp_path,
        paths=(".github/workflows/test.yml",),
        selected=frozenset({"actionlint"}),
        runner=FakeProcessExecutor(runner),
    )
    assert reports[0].completion is Completion.COMPLETE
    assert any(argument.startswith("-shellcheck=") and argument != "-shellcheck=" for argument in calls[-1])
    assert "-pyflakes=" in calls[-1]


@pytest.mark.parametrize(("status", "payload"), [(1, "[]"), (0, "{}"), (3, "[]")])
def test_actionlint_broken_protocol_is_fatal(tmp_path: Path, status: int, payload: str) -> None:
    _file(tmp_path, ".github/workflows/test.yml")

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        return (
            ProcessOutput(0, "version: 0.12.0", "")
            if argv[0] == "shellcheck"
            else ProcessOutput(0, "1.7.12", "")
            if "-version" in argv
            else ProcessOutput(status, payload, "")
        )

    reports = analyze_sources(
        root=tmp_path,
        paths=(".github/workflows/test.yml",),
        selected=frozenset({"actionlint"}),
        runner=FakeProcessExecutor(runner),
    )
    assert reports[0].completion is Completion.FAILED
    assert reports[0].issues


def test_actionlint_authored_byte_column(tmp_path: Path) -> None:
    _file(tmp_path, "workflow.yml", "é x\n")
    payload = '[{"kind":"syntax-check","message":"bad","filepath":"workflow.yml","line":1,"column":4}]'
    findings = parse_actionlint(payload, tmp_path)
    assert findings[0].location.position is not None
    assert findings[0].location.position.character == 2


def test_actionlint_preserves_declared_runners_without_importing_ignores(tmp_path: Path) -> None:
    _file(tmp_path, ".github/workflows/test.yml")
    _file(
        tmp_path,
        ".github/actionlint.yaml",
        'self-hosted-runner:\n  labels: [blacksmith-2vcpu-ubuntu-2404]\nignore: [".*"]\n',
    )
    configurations: list[object] = []

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        if argv[0] == "shellcheck":
            return ProcessOutput(0, "version: 0.12.0", "")
        if "-version" in argv:
            return ProcessOutput(0, "1.7.12", "")
        configurations.append(parse_json(Path(argv[argv.index("-config-file") + 1]).read_text(encoding="utf-8")))
        return ProcessOutput(0, "", "")

    reports = analyze_sources(
        root=tmp_path,
        paths=(".github/workflows/test.yml",),
        selected=frozenset({"actionlint"}),
        runner=FakeProcessExecutor(runner),
    )
    assert reports[0].completion is Completion.COMPLETE
    assert configurations == [{"self-hosted-runner": {"labels": ["blacksmith-2vcpu-ubuntu-2404"]}}]


@pytest.mark.parametrize("declaration", ["labels: [1]", 'labels: [""]', "labels: blacksmith"])
def test_actionlint_invalid_runner_labels_fail_closed(tmp_path: Path, declaration: str) -> None:
    _file(tmp_path, ".github/workflows/test.yml")
    _file(tmp_path, ".github/actionlint.yaml", f"self-hosted-runner:\n  {declaration}\n")

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert argv[0] == "shellcheck"
        return ProcessOutput(0, "version: 0.12.0", "")

    reports = analyze_sources(
        root=tmp_path,
        paths=(".github/workflows/test.yml",),
        selected=frozenset({"actionlint"}),
        runner=FakeProcessExecutor(runner),
    )
    assert reports[0].completion is Completion.FAILED
    assert "non-empty strings" in reports[0].issues[0].message


def test_hadolint_json_strict_severity(tmp_path: Path) -> None:
    _file(tmp_path, "Dockerfile")
    payload = '[{"code":"DL3008","message":"pin","file":"Dockerfile","line":1,"column":1,"level":"warning"}]'
    assert parse_hadolint(payload, tmp_path)[0].severity.value == "error"
    with pytest.raises(ValueError, match="unknown severity"):
        parse_hadolint(payload.replace("warning", "unknown"), tmp_path)


def test_native_reports_keep_per_file_positions_and_refresh_changed_sources(tmp_path: Path) -> None:
    first = _file(tmp_path, "Dockerfile", "é x\n")
    _file(tmp_path, "build.dockerfile", "😀 z\n")
    payload = json.dumps(
        [
            {"code": "DL3008", "message": "pin", "file": name, "line": 1, "column": 3, "level": "warning"}
            for name in ("Dockerfile", "build.dockerfile", "Dockerfile")
        ]
    )

    def positions() -> list[tuple[str, int, int | None]]:
        findings = parse_hadolint(payload, tmp_path)
        return [
            (finding.location.path, finding.location.position.character, finding.location.position.byte_offset)
            for finding in findings
            if finding.location.position is not None
        ]

    assert positions() == [("Dockerfile", 2, 3), ("build.dockerfile", 3, 5), ("Dockerfile", 2, 3)]
    first.write_text("😀 x\n", encoding="utf-8")
    assert positions() == [("Dockerfile", 3, 5), ("build.dockerfile", 3, 5), ("Dockerfile", 3, 5)]


@pytest.mark.parametrize(
    ("name", "selected"),
    [
        pytest.param("Dockerfile", True, id="canonical"),
        pytest.param("python/integration/Dockerfile.migrate", True, id="dockerfile-variant"),
        pytest.param("containers/release.dockerfile", True, id="dockerfile-extension"),
        pytest.param("containers/DOCKERFILE.Debug", True, id="case-insensitive-variant"),
        pytest.param(".dockerignore", False, id="root-ignore"),
        pytest.param("python/integration/Dockerfile.migrate.dockerignore", False, id="variant-ignore"),
        pytest.param("Dockerfile.dockerignore", False, id="canonical-ignore"),
        pytest.param("dockerfile-example.txt", False, id="unrelated-name"),
    ],
)
def test_hadolint_selects_dockerfile_variants_without_ignore_files(
    tmp_path: Path, name: str, *, selected: bool
) -> None:
    path = _file(tmp_path, name, "FROM scratch\n")
    calls: list[tuple[str, ...]] = []

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        calls.append(tuple(argv))
        return ProcessOutput(0, "Haskell Dockerfile Linter 2.17.0" if "--version" in argv else "[]", "")

    reports = analyze_sources(
        root=tmp_path, paths=(name,), selected=frozenset({"hadolint"}), runner=FakeProcessExecutor(runner)
    )
    if selected:
        assert len(reports) == 1
        assert reports[0].completion is Completion.COMPLETE
        assert reports[0].file_count == 1
        assert calls[-1][-1] == str(path)
    else:
        assert reports == ()
        assert calls == []


def test_tflint_scope_is_relative_to_project(tmp_path: Path) -> None:
    _file(tmp_path, "iac/main.tf")
    payload = json.dumps(
        {
            "errors": [],
            "issues": [
                {
                    "rule": {"name": "terraform_typed_variables", "severity": "warning"},
                    "message": "type",
                    "range": {"filename": "main.tf", "start": {"line": 1, "column": 1}},
                }
            ],
        }
    )
    finding = parse_tflint(payload, tmp_path, cwd=tmp_path / "iac")[0]
    assert finding.location.path == "iac/main.tf"
    assert finding.severity is Severity.ERROR
    with pytest.raises(ValueError, match="execution errors"):
        parse_tflint('{"errors":[{"message":"plugin failure"}],"issues":[]}', tmp_path)


def _tflint_payload(*starts: dict[str, int]) -> str:
    issues = [
        {
            "rule": {"name": "terraform_required_version", "severity": "warning"},
            "message": 'terraform "required_version" attribute is required',
            "range": {"filename": "terraform.tf" if start["line"] < 1 else "main.tf", "start": start},
        }
        for start in starts
    ]
    return json.dumps({"errors": [], "issues": issues})


def test_a_tflint_finding_about_the_whole_module_keeps_every_finding(tmp_path: Path) -> None:
    _file(tmp_path, "iac/main.tf")

    findings = parse_tflint(
        _tflint_payload({"line": 0, "column": 0}, {"line": 1, "column": 1}), tmp_path, cwd=tmp_path / "iac"
    )

    assert [(item.location.path, item.location.position is None) for item in findings] == [
        ("iac", True),
        ("iac/main.tf", False),
    ]
    assert {(item.rule_id, item.severity) for item in findings} == {("terraform_required_version", Severity.ERROR)}


@pytest.mark.parametrize(
    "start",
    [
        pytest.param({"line": 0, "column": 1}, id="line-only"),
        pytest.param({"line": -1, "column": 0}, id="negative"),
        pytest.param({"line": 99, "column": 1}, id="past-the-end"),
    ],
)
def test_a_broken_tflint_position_is_still_no_result(tmp_path: Path, start: dict[str, int]) -> None:
    _file(tmp_path, "main.tf")

    with pytest.raises(ValueError, match=r"requires integer|outside its source"):
        parse_tflint(_tflint_payload(start), tmp_path)


def _unused_provider_payload(provider: str) -> str:
    return json.dumps(
        {
            "errors": [],
            "issues": [
                {
                    "rule": {"name": "terraform_unused_required_providers", "severity": "warning"},
                    "message": f"provider '{provider}' is declared in required_providers but not used by the module",
                    "range": {"filename": "versions.tf", "start": {"line": 1, "column": 1}},
                }
            ],
        }
    )


_REMOVED_MANIFEST = """removed {
  lifecycle {
    destroy = false
  }
  from = kubernetes_manifest.secret
}
"""


@pytest.mark.parametrize(
    ("provider", "sources", "reported"),
    [
        pytest.param("kubernetes", {"removed.tf": _REMOVED_MANIFEST}, 0, id="serves-a-removed-resource"),
        pytest.param("archive", {"removed.tf": _REMOVED_MANIFEST}, 1, id="other-provider"),
        pytest.param("kube", {"removed.tf": _REMOVED_MANIFEST}, 1, id="shorter-name"),
        pytest.param("kubernetes", {}, 1, id="no-removed-block"),
        pytest.param("kubernetes", {"child/removed.tf": _REMOVED_MANIFEST}, 1, id="removed-in-another-module"),
        pytest.param(
            "kubernetes", {"moved.tf": _REMOVED_MANIFEST.replace("removed {", "moved {")}, 1, id="moved-resource"
        ),
        pytest.param(
            "kubernetes",
            {"removed.tf": "".join(f"# {line}\n" for line in _REMOVED_MANIFEST.splitlines())},
            1,
            id="commented-out",
        ),
        pytest.param(
            "kubernetes",
            {"removed.tf": _REMOVED_MANIFEST.replace("  from", "  # from")},
            1,
            id="commented-address",
        ),
    ],
)
def test_a_provider_is_unused_only_when_no_removed_block_needs_it(
    tmp_path: Path, provider: str, sources: dict[str, str], reported: int
) -> None:
    _file(tmp_path, "iac/versions.tf")
    for name, source in sources.items():
        path = tmp_path / "iac" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")

    findings = parse_tflint(_unused_provider_payload(provider), tmp_path, cwd=tmp_path / "iac")

    assert len(findings) == reported


def test_terraform_validate_counts_and_missing_providers(tmp_path: Path) -> None:
    assert parse_terraform('{"format_version":"1.0","valid":true,"error_count":0,"diagnostics":[]}', tmp_path) == ()
    with pytest.raises(ValueError, match="validity and error count"):
        parse_terraform('{"format_version":"1.0","valid":false,"error_count":0,"diagnostics":[]}', tmp_path)
    with pytest.raises(ValueError, match=r"Missing required provider; run `terraform init -backend=false`"):
        parse_terraform(
            '{"format_version":"1.0","valid":false,"error_count":1,'
            '"diagnostics":[{"severity":"error","summary":"Missing required provider"}]}',
            tmp_path,
        )


@pytest.mark.parametrize(
    ("summary", "subpath", "expected"),
    [
        pytest.param("Missing required provider", None, "run `terraform init -backend=false`", id="no-cwd"),
        pytest.param("Missing required provider", ".", "run `terraform init -backend=false`", id="repo-root"),
        pytest.param(
            "Module not installed", "iac/prod", "run `terraform -chdir=iac/prod init -backend=false`", id="subdir"
        ),
        pytest.param(
            "Module not installed",
            "iac/my prod",
            "run `terraform -chdir='iac/my prod' init -backend=false`",
            id="spaced-subdir",
        ),
        pytest.param(
            "Required plugins are not installed",
            "../external-tf",
            r"run `terraform -chdir=.*external-tf init -backend=false`",
            id="outside-root",
        ),
    ],
)
def test_terraform_missing_inputs_include_init_hint(
    tmp_path: Path, summary: str, subpath: str | None, expected: str
) -> None:
    payload = json.dumps(
        {
            "format_version": "1.0",
            "valid": False,
            "error_count": 1,
            "diagnostics": [{"severity": "error", "summary": summary}],
        }
    )
    cwd = None if subpath is None else tmp_path / subpath
    with pytest.raises(ValueError, match=rf"{summary}; {expected}"):
        parse_terraform(payload, tmp_path, cwd=cwd)


_NO_PACKAGE = (
    "registry.terraform.io/hashicorp/{0}: there is no package for registry.terraform.io/hashicorp/{0} 3.3.2 "
    "cached in .terraform/providers"
)
_WRONG_CHECKSUM = (
    "registry.terraform.io/hashicorp/{0}: the cached package for registry.terraform.io/hashicorp/{0} 3.3.2 "
    "(in .terraform/providers) does not match any of the checksums recorded in the dependency lock file"
)


def _several(*problems: str) -> str:
    return "missing or corrupted provider plugins:" + "".join(f"\n  - {problem}" for problem in problems)


def _rejected(summary: str, place: dict[str, object] | None = None) -> str:
    diagnostic = {"severity": "error", "summary": summary, "detail": "", "range": place}
    return json.dumps({"format_version": "1.0", "valid": False, "error_count": 1, "diagnostics": [diagnostic]})


@pytest.mark.parametrize(
    "summary",
    [
        pytest.param(_NO_PACKAGE.format("null"), id="one"),
        pytest.param(_several(_NO_PACKAGE.format("null"), _NO_PACKAGE.format("random")), id="several"),
    ],
)
def test_providers_that_are_not_installed_are_no_error_in_the_code(tmp_path: Path, summary: str) -> None:
    with pytest.raises(ValueError, match=r"lock file are not installed; run `terraform -chdir=iac init -backend=fal"):
        parse_terraform(_rejected(summary), tmp_path, cwd=tmp_path / "iac")


@pytest.mark.parametrize(
    "summary",
    [
        pytest.param(_WRONG_CHECKSUM.format("null"), id="checksum"),
        pytest.param(_several(_NO_PACKAGE.format("null"), _WRONG_CHECKSUM.format("random")), id="absent-and-checksum"),
        pytest.param("Inconsistent dependency lock file", id="outdated-lock"),
    ],
)
def test_a_lock_file_that_cannot_match_stays_an_error(tmp_path: Path, summary: str) -> None:
    [finding] = parse_terraform(_rejected(summary), tmp_path, cwd=tmp_path / "iac")

    assert finding.message == summary
    assert finding.severity is Severity.ERROR


def test_a_finding_inside_a_file_is_never_taken_for_an_absent_provider(tmp_path: Path) -> None:
    _file(tmp_path, "main.tf")
    place: dict[str, object] = {"filename": "main.tf", "start": {"line": 1, "column": 1}}

    [finding] = parse_terraform(_rejected(_NO_PACKAGE.format("null"), place), tmp_path)

    assert finding.location.path == "main.tf"


def test_terraform_validate_report_includes_chdir_init_hint(tmp_path: Path) -> None:
    _file(tmp_path, "iac/prod/main.tf", 'module "app" {\n  source = "./app"\n}\n')
    payload = json.dumps(
        {
            "format_version": "1.0",
            "valid": False,
            "error_count": 1,
            "diagnostics": [{"severity": "error", "summary": "Module not installed"}],
        }
    )

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        if "version" in argv:
            return ProcessOutput(0, "Terraform v1.17.3", "")
        if "fmt" in argv:
            return ProcessOutput(0, "", "")
        assert cwd == tmp_path / "iac/prod"
        return ProcessOutput(1, payload, "")

    reports = analyze_sources(
        root=tmp_path,
        paths=("iac/prod/main.tf",),
        selected=frozenset({"terraform"}),
        trust_repository_code=True,
        runner=FakeProcessExecutor(runner),
    )
    validate = next(report for report in reports if report.name == "terraform")
    assert validate.completion is Completion.FAILED
    assert validate.issues[0].message == "Module not installed; run `terraform -chdir=iac/prod init -backend=false`"


def test_untrusted_terraform_only_formats_and_never_initializes(tmp_path: Path) -> None:
    _file(tmp_path, "iac/main.tf")
    calls: list[tuple[str, ...]] = []

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        calls.append(tuple(argv))
        if "version" in argv:
            return ProcessOutput(0, "Terraform v1.17.3", "")
        return ProcessOutput(0, "", "")

    reports = analyze_sources(
        root=tmp_path,
        paths=("iac/main.tf",),
        selected=frozenset({"terraform", "tflint"}),
        runner=FakeProcessExecutor(runner),
    )
    assert reports[0].completion is Completion.COMPLETE
    assert reports[1].completion is Completion.FAILED
    assert reports[2].completion is Completion.FAILED
    assert not any("init" in call or "validate" in call for call in calls)


def test_compose_static_contract_is_explicit(tmp_path: Path) -> None:
    _file(tmp_path, "compose.yaml")
    calls: list[tuple[str, ...]] = []

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        calls.append(tuple(argv))
        return ProcessOutput(0, '{"version":"v5.6.1"}' if "version" in argv else '{"services":{}}', "")

    reports = analyze_sources(
        root=tmp_path,
        paths=("compose.yaml",),
        selected=frozenset({"compose"}),
        runner=FakeProcessExecutor(runner),
        compose_version="5.6.1",
    )
    assert reports[0].name == "compose-static"
    assert reports[0].completion is Completion.COMPLETE
    assert "--no-interpolate" in calls[-1]
    assert "--no-env-resolution" in calls[-1]


def test_compose_missing_consumer_pin_is_fatal(tmp_path: Path) -> None:
    _file(tmp_path, "compose.yaml")
    reports = analyze_sources(root=tmp_path, paths=("compose.yaml",), selected=frozenset({"compose"}))
    assert reports[0].completion is Completion.FAILED
    assert reports[0].diagnostics == ()
    assert "compose_version" in reports[0].issues[0].message


def test_json_terraform_is_never_passed_to_native_formatter(tmp_path: Path) -> None:
    _file(tmp_path, "main.tf.json", "{}\n")
    calls: list[tuple[str, ...]] = []

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        calls.append(tuple(argv))
        return ProcessOutput(0, "Terraform v1.17.3", "")

    reports = analyze_sources(
        root=tmp_path, paths=("main.tf.json",), selected=frozenset({"terraform"}), runner=FakeProcessExecutor(runner)
    )
    assert reports[0].file_count == 0
    assert reports[1].completion is Completion.FAILED
    assert not any("fmt" in call or "init" in call for call in calls)


def test_terraform_formats_variables_and_tests_without_validating_them_as_modules(tmp_path: Path) -> None:
    names = ("values/dev.tfvars", "tests/routing.tftest.hcl", "data/dev.tfvars.json", "data/routing.tftest.json")
    paths = tuple(_file(tmp_path, name, "{}\n") for name in names)
    calls: list[tuple[str, ...]] = []

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        calls.append(tuple(argv))
        if "version" in argv:
            return ProcessOutput(0, "Terraform v1.17.3", "")
        assert tuple(argv) == ("terraform", "fmt", "-check", "-list=true", *map(str, paths[:2]))
        return ProcessOutput(3, f"{paths[0]}\n{paths[1]}\n", "")

    reports = analyze_sources(
        root=tmp_path,
        paths=names,
        selected=frozenset({"terraform", "tflint"}),
        trust_repository_code=True,
        runner=FakeProcessExecutor(runner),
    )
    assert len(reports) == 1
    assert reports[0].completion is Completion.COMPLETE
    assert reports[0].file_count == 2
    assert [diagnostic.location.path for diagnostic in reports[0].diagnostics] == list(names[:2])
    assert len(calls) == 2


def test_reported_path_cannot_escape_repository(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not in the subpath"):
        parse_actionlint(
            '[{"kind":"syntax","message":"bad","filepath":"../outside.yml","line":1,"column":1}]', tmp_path
        )


def test_zizmor_is_owned_by_the_canonical_security_adapter(tmp_path: Path) -> None:
    _file(tmp_path, ".github/workflows/test.yml")
    _file(tmp_path, "action.yml")
    calls: list[tuple[str, ...]] = []

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        calls.append(tuple(argv))
        return ProcessOutput(0, "", "")

    reports = analyze_sources(
        root=tmp_path,
        paths=(".github/workflows/test.yml", "action.yml"),
        selected=frozenset({"zizmor"}),
        runner=FakeProcessExecutor(runner),
    )
    assert reports == ()
    assert calls == []
