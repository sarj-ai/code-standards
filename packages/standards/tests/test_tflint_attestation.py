from __future__ import annotations

import json
import operator
import sys
import threading
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.diagnostics import Completion
from sarj_standards.libs.linting import devops_source
from sarj_standards.libs.linting.devops_source import analyze_sources
from sarj_standards.libs.linting.devops_tools import TOOLS, NativeTool
from sarj_standards.libs.linting.external import ProcessOutput, run_process
from tests.process_fakes import FakeProcessExecutor


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from sarj_standards.libs.linting.process import ProcessExecutor


def _source(*, root: Path, project: str) -> str:
    relative = f"{project}/main.tf"
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('output "example" { value = "public" }\n')
    return relative


def test_tflint_reuses_attestation_per_project_without_cross_invocation_cache(*, tmp_path: Path) -> None:
    paths = tuple(_source(root=tmp_path, project=project) for project in ("one", "two"))
    calls: list[tuple[Path, str, bool]] = []

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        calls.append(
            (cwd, "version" if "--version" in argv else "analysis", tuple(argv[1:]) != TOOLS["tflint"].version_args)
        )
        if "--version" in argv:
            return ProcessOutput(0, "TFLint version 0.66.0\n+ ruleset.google (0.41.0)", "")
        return ProcessOutput(0, '{"errors":[],"issues":[]}', "")

    for _ in range(2):
        calls.clear()
        reports = analyze_sources(
            root=tmp_path,
            paths=paths,
            selected=frozenset({"tflint"}),
            trust_repository_code=True,
            runner=FakeProcessExecutor(runner),
        )
        assert all(report.completion is Completion.COMPLETE for report in reports)
        assert all(report.version == "0.66.0" for report in reports)
        # Projects run concurrently; each keeps its own attestation order.
        assert sorted(calls, key=operator.itemgetter(0)) == [
            (tmp_path / "one", "version", False),
            (tmp_path / "one", "version", True),
            (tmp_path / "one", "analysis", True),
            (tmp_path / "two", "version", False),
            (tmp_path / "two", "version", True),
            (tmp_path / "two", "analysis", True),
        ]


def test_tflint_projects_overlap_and_keep_project_report_order(*, tmp_path: Path) -> None:
    paths = tuple(_source(root=tmp_path, project=project) for project in ("one", "two"))
    second_started = threading.Event()

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        if "--version" in argv:
            return ProcessOutput(0, "TFLint version 0.66.0\n+ ruleset.google (0.41.0)", "")
        issues: list[object] = []
        if cwd.name == "two":
            second_started.set()
        else:
            # The first project finishes only after the second has started.
            assert second_started.wait(timeout=10)
            issues.append(
                {
                    "rule": {"name": "terraform_typed_variables", "severity": "warning"},
                    "message": "type",
                    "range": {"filename": "main.tf", "start": {"line": 1, "column": 1}},
                }
            )
        return ProcessOutput(2 if issues else 0, json.dumps({"errors": [], "issues": issues}), "")

    reports = analyze_sources(
        root=tmp_path,
        paths=paths,
        selected=frozenset({"tflint"}),
        trust_repository_code=True,
        runner=FakeProcessExecutor(runner),
    )
    assert [report.completion for report in reports] == [Completion.COMPLETE, Completion.COMPLETE]
    assert [[item.location.path for item in report.diagnostics] for report in reports] == [["one/main.tf"], []]


@pytest.mark.parametrize(
    ("version", "version_status", "plugin", "plugin_status", "payload", "status"),
    [
        pytest.param("0.63.0", 0, "0.41.0", 0, '{"errors":[],"issues":[]}', 0, id="wrong-binary-version"),
        pytest.param("0.66.0", 1, "0.41.0", 0, '{"errors":[],"issues":[]}', 0, id="failed-attestation"),
        pytest.param("0.66.0", 0, "0.38.0", 0, '{"errors":[],"issues":[]}', 0, id="wrong-plugin-version"),
        pytest.param("0.66.0", 0, "", 0, '{"errors":[],"issues":[]}', 0, id="missing-plugin"),
        pytest.param("0.66.0", 0, "0.41.0", 1, '{"errors":[],"issues":[]}', 0, id="failed-plugin-version"),
        pytest.param("0.66.0", 0, "0.41.0", 0, "not json", 0, id="malformed-json"),
        pytest.param("0.66.0", 0, "0.41.0", 0, "{}", 0, id="missing-fields"),
        pytest.param(
            "0.66.0", 0, "0.41.0", 0, '{"errors":[{"message":"failure"}],"issues":[]}', 0, id="reported-errors"
        ),
        pytest.param("0.66.0", 0, "0.41.0", 0, '{"errors":[],"issues":[]}', 2, id="finding-exit-without-findings"),
        pytest.param("0.66.0", 0, "0.41.0", 0, '{"errors":[],"issues":[]}', 1, id="unexpected-exit"),
    ],
)
def test_tflint_reuse_preserves_fail_closed_protocols(
    *, tmp_path: Path, version: str, version_status: int, plugin: str, plugin_status: int, payload: str, status: int
) -> None:
    path = _source(root=tmp_path, project="project")

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path / "project"
        if "--version" in argv:
            if tuple(argv[1:]) == TOOLS["tflint"].version_args:
                return ProcessOutput(version_status, f"TFLint version {version}", "")
            return ProcessOutput(plugin_status, f"TFLint version {version}\n+ ruleset.google ({plugin})", "")
        return ProcessOutput(status, payload, "")

    reports = analyze_sources(
        root=tmp_path,
        paths=(path,),
        selected=frozenset({"tflint"}),
        trust_repository_code=True,
        runner=FakeProcessExecutor(runner),
    )
    assert reports[0].completion is Completion.FAILED
    assert reports[0].issues
    assert not reports[0].diagnostics


@pytest.mark.parametrize("status", [0, 2])
def test_tflint_reuse_retains_native_diagnostic_locations(*, tmp_path: Path, status: int) -> None:
    path = _source(root=tmp_path, project="project")
    payload = json.dumps(
        {
            "errors": [],
            "issues": [
                {
                    "rule": {"name": "example", "severity": "warning"},
                    "message": "example",
                    "range": {"filename": "main.tf", "start": {"line": 1, "column": 1}},
                }
            ],
        }
    )

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path / "project"
        if "--version" in argv:
            return ProcessOutput(0, "TFLint version 0.66.0\n+ ruleset.google (0.41.0)", "")
        return ProcessOutput(status, payload, "")

    reports = analyze_sources(
        root=tmp_path,
        paths=(path,),
        selected=frozenset({"tflint"}),
        trust_repository_code=True,
        runner=FakeProcessExecutor(runner),
    )
    assert reports[0].completion is Completion.COMPLETE
    assert len(reports[0].diagnostics) == 1
    assert reports[0].diagnostics[0].location.path == path
    assert reports[0].diagnostics[0].severity.value == "error"


def test_tflint_untrusted_inputs_never_attest_or_execute(*, tmp_path: Path) -> None:
    path = _source(root=tmp_path, project="project")

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        pytest.fail(f"untrusted input must not execute {argv!r} at {cwd!r}")

    reports = analyze_sources(
        root=tmp_path, paths=(path,), selected=frozenset({"tflint"}), runner=FakeProcessExecutor(runner)
    )
    assert reports[0].completion is Completion.FAILED
    assert reports[0].issues


@pytest.mark.parametrize("requested", ["true", "false", "malformed"])
@pytest.mark.parametrize(
    "arguments", [pytest.param(("--version",), id="version"), pytest.param(("--format=json",), id="analysis")]
)
def test_native_process_disables_update_checks(
    *, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, requested: str, arguments: tuple[str, ...]
) -> None:
    probe = tmp_path / "environment_probe.py"
    probe.write_text(
        'import json\nimport os\nprint(json.dumps({"tflint": os.getenv("TFLINT_DISABLE_VERSION_CHECK"), "terraform": os.getenv("CHECKPOINT_DISABLE"), "lang": os.getenv("LANG"), "secret": "SARJ_PROBE_SECRET" in os.environ}))\n'
    )
    monkeypatch.setenv("TFLINT_DISABLE_VERSION_CHECK", requested)
    monkeypatch.setenv("CHECKPOINT_DISABLE", requested)
    monkeypatch.setenv("LANG", "C")
    monkeypatch.setenv("SARJ_PROBE_SECRET", "private")
    result = run_process((sys.executable, str(probe), *arguments), cwd=tmp_path)
    assert result.returncode == 0
    assert json.loads(result.stdout) == {"tflint": "true", "terraform": "true", "lang": "C", "secret": False}


def test_tflint_analysis_uses_the_executable_that_attested_its_plugin(
    *, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _source(root=tmp_path, project="project")
    verified = tmp_path / "verified-tflint"
    replacement = tmp_path / "replacement-tflint"
    lookups: list[Path] = []
    calls: list[tuple[str, ...]] = []

    def checked_tool(name: str, *, root: Path, runner: ProcessExecutor) -> NativeTool:
        assert name == "tflint"
        assert root == tmp_path / "project"
        assert runner is executor
        binary = verified if not lookups else replacement
        lookups.append(binary)
        return NativeTool(
            name=name,
            version="0.66.0",
            version_args=("--version",),
            version_pattern="",
            finding_exits=frozenset({2}),
            executable=binary,
        )

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path / "project"
        calls.append(tuple(argv))
        if "--version" in argv:
            return ProcessOutput(0, "TFLint version 0.66.0\n+ ruleset.google (0.41.0)", "")
        return ProcessOutput(0, '{"errors":[],"issues":[]}', "")

    executor = FakeProcessExecutor(runner)
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- default executable discovery is under test; injected process runners bypass its absolute-path resolver.
        devops_source, "checked_tool", checked_tool
    )
    reports = analyze_sources(
        root=tmp_path,
        paths=(path,),
        selected=frozenset({"tflint"}),
        trust_repository_code=True,
        runner=executor,
    )
    assert reports[0].completion is Completion.COMPLETE
    assert lookups == [verified]
    assert [argv[0] for argv in calls] == [str(verified), str(verified)]


def _unused_provider_payload(provider: str) -> str:
    return json.dumps(
        {
            "errors": [],
            "issues": [
                {
                    "rule": {"name": "terraform_unused_required_providers", "severity": "warning"},
                    "message": f"provider '{provider}' is declared in required_providers but not used by the module",
                    "range": {"filename": "main.tf", "start": {"line": 1, "column": 1}},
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
        pytest.param("kubernetes", {"removed.tf": f"/*\n{_REMOVED_MANIFEST}*/\n"}, 1, id="inside-a-block-comment"),
    ],
)
def test_a_provider_is_unused_only_when_no_removed_block_needs_it(
    tmp_path: Path, provider: str, sources: dict[str, str], reported: int
) -> None:
    path = _source(root=tmp_path, project="iac")
    for name, source in sources.items():
        written = tmp_path / "iac" / name
        written.parent.mkdir(parents=True, exist_ok=True)
        written.write_text(source, encoding="utf-8")

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path / "iac"
        if "--version" in argv:
            return ProcessOutput(0, "TFLint version 0.66.0\n+ ruleset.google (0.41.0)", "")
        return ProcessOutput(2, _unused_provider_payload(provider), "")

    [report] = analyze_sources(
        root=tmp_path,
        paths=(path,),
        selected=frozenset({"tflint"}),
        trust_repository_code=True,
        runner=FakeProcessExecutor(runner),
    )

    assert report.completion is Completion.COMPLETE
    assert len(report.diagnostics) == reported
