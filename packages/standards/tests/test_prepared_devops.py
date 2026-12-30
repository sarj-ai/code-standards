from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from typing import TYPE_CHECKING

from pydantic import JsonValue
import pytest

from sarj_standards.libs.adoption.manifest import Manifest, PreparedTarget, load
from sarj_standards.libs.diagnostics import Completion, ToolReport
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting.external import DEFAULT_EXECUTOR, ProcessOutput
from sarj_standards.libs.linting.prepared_devops import analyze_prepared
from sarj_standards.libs.linting.prepared_kubernetes import NATIVE_CHECKS, OMISSION_CHECK
from sarj_standards.libs.typed_containers import is_object_mapping
from sarj_standards.libs.yaml_boundary import parse_yaml_documents
from tests.process_fakes import FakeProcessExecutor, LegacyProcessFake


if TYPE_CHECKING:
    from collections.abc import Sequence


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@dataclass(frozen=True)
class _ReceiptFixture:
    path: Path
    target: dict[str, JsonValue]


def _receipt(root: Path, *, kind: str = "kubernetes") -> _ReceiptFixture:
    _write(root / "deploy.yaml", "authored source\n")
    directory = root / "prepared"
    _write(directory / "resource.yaml", "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: example\n")
    _write(directory / "schema.json", '{"type":"object","required":["apiVersion","kind","metadata"]}')
    target: dict[str, JsonValue] = {
        "id": "example",
        "source": "deploy.yaml",
        "source_sha256": sha256((root / "deploy.yaml").read_bytes()).hexdigest(),
        "kind": kind,
        "kubernetes_version": "1.33.0",
        "manifests": ["resource.yaml"],
        "schema_bindings": {"v1/ConfigMap": "schema.json"},
    }
    fixture = _ReceiptFixture(directory / "receipt.json", target)
    _refresh_artifacts(fixture)
    return fixture


def _write_receipt(path: Path, target: dict[str, JsonValue]) -> None:
    _write(path, json.dumps({"version": 1, "targets": [target]}))


def _refresh_artifacts(fixture: _ReceiptFixture, manifest: str = "resource.yaml") -> None:
    fixture.target["artifacts"] = {
        name: sha256((fixture.path.parent / name).read_bytes()).hexdigest() for name in (manifest, "schema.json")
    }
    _write_receipt(fixture.path, fixture.target)


def _analyze(root: Path, receipt: Path, native: LegacyProcessFake | None = None) -> tuple[ToolReport, ...]:
    runner = DEFAULT_EXECUTOR if native is None else FakeProcessExecutor(native)
    return analyze_prepared((receipt,), root=root, declared=(PreparedTarget("example", "deploy.yaml"),), runner=runner)


def _native(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
    assert cwd.is_dir()
    if tuple(argv) == ("kubeconform", "-v"):
        return ProcessOutput(0, "v0.8.0\n", "")
    if tuple(argv) == ("kube-linter", "version"):
        return ProcessOutput(0, "0.8.3\n", "")
    if argv[0] == "kubeconform":
        assert "-strict" in argv
        assert "-ignore-missing-schemas" not in argv
        [resource] = parse_yaml_documents(Path(argv[-1]).read_text(encoding="utf-8"))
        assert is_object_mapping(resource)
        metadata = resource["metadata"]
        assert is_object_mapping(metadata)
        return ProcessOutput(
            0,
            json.dumps(
                {
                    "resources": [
                        {
                            "filename": argv[-1],
                            "version": resource["apiVersion"],
                            "kind": resource["kind"],
                            "name": metadata["name"],
                            "status": "statusValid",
                        }
                    ],
                    "summary": {"valid": 1, "invalid": 0, "errors": 0, "skipped": 0},
                }
            ),
            "",
        )
    assert argv[0] == "kube-linter"
    return ProcessOutput(
        0,
        json.dumps(
            {
                "Checks": [{"name": name} for name in NATIVE_CHECKS],
                "Reports": None,
                "Summary": {"ChecksStatus": "Passed", "KubeLinterVersion": "0.8.3"},
            }
        ),
        "",
    )


def test_native_null_clean_report_is_complete(tmp_path: Path) -> None:
    path = _receipt(tmp_path).path
    reports = _analyze(tmp_path, path, _native)
    assert reports[0].completion is Completion.COMPLETE
    assert not reports[0].diagnostics


@pytest.mark.skipif(
    not hasattr(  # sarj-noqa: SARJ557 -- Run the FIFO safety test only when the native OS provides named pipes.
        os, "mkfifo"
    ),
    reason="named pipes require POSIX",
)
def test_fifo_receipt_fails_without_waiting_for_a_writer(tmp_path: Path) -> None:
    path = tmp_path / "receipt.json"
    os.mkfifo(path)
    result = subprocess.run(
        (
            sys.executable,
            "-c",
            (
                "from pathlib import Path; import sys; "
                "from sarj_standards.libs.adoption.manifest import PreparedTarget; "
                "from sarj_standards.libs.linting.prepared_devops import analyze_prepared; "
                "report, = analyze_prepared((Path(sys.argv[1]),), root=Path(sys.argv[2]), "
                "declared=(PreparedTarget('example', 'deploy.yaml'),)); "
                "assert report.issues; print(report.issues[0].message)"
            ),
            str(path),
            str(tmp_path),
        ),
        capture_output=True,
        check=True,
        text=True,
        timeout=10,
    )
    assert "bounded regular file" in result.stdout


def test_receipt_growth_after_stat_cannot_bypass_byte_bound(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _receipt(tmp_path).path
    limit = 2 * 1024 * 1024
    content = path.read_bytes()
    path.write_bytes(content + b" " * (limit - len(content)))
    original_stat = os.stat

    def stat_then_grow(
        file: int | str | bytes | os.PathLike[str] | os.PathLike[bytes],
        *,
        dir_fd: int | None = None,
        follow_symlinks: bool = True,
    ) -> os.stat_result:
        result = original_stat(file, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
        if file == path and follow_symlinks:
            path.write_bytes(content + b" " * limit)
        return result

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- real stat/read race; reader injection skips this boundary.
        os, "stat", stat_then_grow
    )
    [report] = _analyze(tmp_path, path, _native)
    assert report.completion is Completion.FAILED
    assert "bounded regular file" in report.issues[0].message


@pytest.mark.parametrize("stage", ["install", "upgrade"], ids=("install-hook", "upgrade-hook"))
def test_real_helm_stages_keep_ordinary_hooks_in_security_validation(tmp_path: Path, stage: str) -> None:
    fixture = _helm_receipt(tmp_path, stage)
    reports = _analyze(tmp_path, fixture.path)
    assert reports[0].completion is Completion.COMPLETE
    assert [item.rule_id for item in reports[0].diagnostics] == [OMISSION_CHECK]


def _helm_receipt(root: Path, stage: str) -> _ReceiptFixture:
    fixture = _receipt(root, kind="helm")
    directory = fixture.path.parent
    archive = directory / "chart.tgz"
    _write_hook_chart(archive)
    _write(directory / "resource.yaml", _hook_resource(f"pre-{stage}"))
    fixture.target.update(
        {
            "helm_version": "4.3.3",
            "release": "example",
            "namespace": "work",
            "stage": stage,
            "archive": archive.name,
            "archive_sha256": sha256(archive.read_bytes()).hexdigest(),
            "schema_bindings": {"v1/Pod": "schema.json"},
        }
    )
    _refresh_artifacts(fixture)
    return fixture


def _write_hook_chart(path: Path) -> None:
    files = {
        "example/Chart.yaml": "apiVersion: v2\nname: example\nversion: 1.0.0\ndescription: Hook security fixture\n",
        "example/values.yaml": "{}\n",
        "example/values.schema.json": '{"type":"object"}',
        "example/templates/hook.yaml": _hook_resource(
            "{{ if .Release.IsUpgrade }}pre-upgrade{{ else }}pre-install{{ end }}"
        ),
    }
    with tarfile.open(path, "w:gz") as archive:
        for name, text in files.items():
            body = text.encode()
            member = tarfile.TarInfo(name)
            member.size = len(body)
            archive.addfile(member, BytesIO(body))


def _hook_resource(hook: str) -> str:
    return (
        "apiVersion: v1\nkind: Pod\nmetadata:\n  name: ordinary-hook\n  annotations:\n"
        f"    helm.sh/hook: {hook}\nspec:\n  containers:\n  - name: helper\n"
        "    image: example@sha256:0000000000000000000000000000000000000000000000000000000000000000\n"
        "    securityContext:\n      runAsNonRoot: true\n"
    )


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("id", "unknown", "duplicated, undeclared, or bound to the wrong source"),
        ("source", "other.yaml", "duplicated, undeclared, or bound to the wrong source"),
        ("source_sha256", "0" * 64, "hash does not match"),
        ("kind", "unrecognized", "Input should be"),
        ("unexpected", "extra", "unsupported fields"),
    ],
)
def test_rejects_unknown_identity_and_stale_source(tmp_path: Path, key: str, value: str, expected: str) -> None:
    fixture = _receipt(tmp_path)
    fixture.target[key] = value
    _write_receipt(fixture.path, fixture.target)
    [report] = _analyze(tmp_path, fixture.path, _native)
    assert report.completion is Completion.FAILED
    assert expected in report.issues[0].message
    assert not report.diagnostics


def _assert_target_failure(
    root: Path,
    receipts: Sequence[Path],
    targets: Sequence[PreparedTarget],
    selected: Sequence[str],
    expected: str,
) -> None:
    [report] = analyze_prepared(
        receipts, root=root, declared=targets, selected=selected, runner=FakeProcessExecutor(_native)
    )
    assert report.completion is Completion.FAILED
    assert expected in report.issues[0].message


def test_missing_and_duplicate_targets_are_infrastructure_failures(tmp_path: Path) -> None:
    path = _receipt(tmp_path).path
    declared = (PreparedTarget("example", "deploy.yaml"), PreparedTarget("second", "deploy.yaml"))
    _assert_target_failure(tmp_path, (path,), (), (), "at least one declared target")
    _assert_target_failure(tmp_path, (path,), declared, (), "missing prepared targets")
    _assert_target_failure(tmp_path, (path, path), declared, ("example",), "multiple receipts")
    _assert_target_failure(tmp_path, (path,), declared, ("example", "example"), "duplicate or undeclared")
    _assert_target_failure(tmp_path, (path,), declared, ("unknown",), "duplicate or undeclared")
    [ok] = analyze_prepared(
        (path,), root=tmp_path, declared=declared, selected=("example",), runner=FakeProcessExecutor(_native)
    )
    assert ok.completion is Completion.COMPLETE


@pytest.mark.parametrize(
    "name", ["../resource.yaml", "{directory}/resource.yaml", "resource\\file.yaml", "sub/../resource.yaml"]
)
def test_artifacts_cannot_escape_receipt_directory(tmp_path: Path, name: str) -> None:
    fixture = _receipt(tmp_path)
    directory = fixture.path.parent
    resource = directory / "resource.yaml"
    name = name.format(directory=directory.as_posix())
    _write(directory / name, resource.read_text(encoding="utf-8"))
    fixture.target["manifests"] = [name]
    _refresh_artifacts(fixture, name)
    [report] = _analyze(tmp_path, fixture.path, _native)
    assert report.completion is Completion.FAILED
    assert "must stay beneath its directory" in report.issues[0].message


def test_hashes_cover_values_and_manifests(tmp_path: Path) -> None:
    path = _receipt(tmp_path).path
    _write(path.parent / "resource.yaml", "changed\n")
    assert _analyze(tmp_path, path, _native)[0].issues


def test_authored_input_changes_invalidate_receipts(tmp_path: Path) -> None:
    fixture = _receipt(tmp_path)
    catalog = _write(tmp_path / "applications.json", "{}")
    fixture.target["source_inputs"] = {
        "deploy.yaml": fixture.target["source_sha256"],
        "applications.json": sha256(catalog.read_bytes()).hexdigest(),
    }
    _write_receipt(fixture.path, fixture.target)
    assert _analyze(tmp_path, fixture.path, _native)[0].completion is Completion.COMPLETE
    _write(catalog, '{"changed":true}')
    assert _analyze(tmp_path, fixture.path, _native)[0].issues


def test_list_resources_are_checked_individually_and_duplicates_rejected(tmp_path: Path) -> None:
    fixture = _receipt(tmp_path)
    resource = _write(
        fixture.path.parent / "resource.yaml",
        "apiVersion: v1\nkind: List\nitems:\n- apiVersion: v1\n  kind: ConfigMap\n  metadata:\n    name: example\n",
    )
    _refresh_artifacts(fixture)
    assert _analyze(tmp_path, fixture.path, _native)[0].completion is Completion.COMPLETE
    _write(resource, "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: example\n---\n" * 2)
    _refresh_artifacts(fixture)
    assert _analyze(tmp_path, fixture.path, _native)[0].issues


def test_local_schema_closure_cannot_fetch_http(tmp_path: Path) -> None:
    fixture = _receipt(tmp_path)
    _write(fixture.path.parent / "schema.json", '{"$ref":"https://example.invalid/schema.json"}')
    _refresh_artifacts(fixture)
    assert _analyze(tmp_path, fixture.path, _native)[0].issues


@pytest.mark.parametrize("explicit_first", [False, True], ids=("omitted-first", "explicit-first"))
def test_target_namespace_cannot_hide_duplicate_workload_identity(tmp_path: Path, explicit_first: bool) -> None:
    fixture = _receipt(tmp_path)
    fixture.target["namespace"] = "work"
    body = "apiVersion: v1\nkind: Pod\nmetadata:\n  name: example\n"
    explicit = f"{body}  namespace: work\n"
    _write(
        fixture.path.parent / "resource.yaml", f"{explicit}---\n{body}" if explicit_first else f"{body}---\n{explicit}"
    )
    _refresh_artifacts(fixture)
    [report] = _analyze(tmp_path, fixture.path, _native)
    assert report.completion is Completion.FAILED
    assert report.issues
    assert "duplicate Kubernetes object identities" in report.issues[0].message


@pytest.mark.parametrize("status", ["statusSkipped", "statusError", "unknown"])
def test_native_missing_schema_and_skipped_resources_never_pass(tmp_path: Path, status: str) -> None:
    path = _receipt(tmp_path).path

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        if argv[0] == "kubeconform" and "-strict" in argv:
            return ProcessOutput(0, json.dumps({"resources": [{"status": status}]}), "")
        return _native(argv, cwd=cwd)

    reports = _analyze(tmp_path, path, runner)
    assert reports[0].issues
    assert not reports[0].diagnostics


def test_manifest_prepared_declarations_round_trip(tmp_path: Path) -> None:
    manifest = Manifest("8.2.0", (), ".", ".", prepared_targets=(PreparedTarget("example", "deploy.yaml"),))
    _write(tmp_path / ".sarj-standards.toml", manifest.render())
    assert load(tmp_path) == manifest


def test_duplicate_declarations_fail(tmp_path: Path) -> None:
    manifest = Manifest(
        "8.2.0",
        (),
        ".",
        ".",
        prepared_targets=(PreparedTarget("example", "deploy.yaml"), PreparedTarget("example", "deploy.yaml")),
    )
    _write(tmp_path / ".sarj-standards.toml", manifest.render())
    with pytest.raises(ValueError, match="duplicate prepared target"):
        load(tmp_path)


@pytest.mark.parametrize("field", ["filename", "version", "kind", "name"])
@pytest.mark.parametrize("missing", [False, True], ids=("mismatched", "missing"))
def test_native_schema_result_must_identify_submitted_resource(field: str, *, missing: bool, tmp_path: Path) -> None:
    path = _receipt(tmp_path).path

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        output = _native(argv, cwd=cwd)
        if argv[0] != "kubeconform" or "-strict" not in argv:
            return output
        parsed = parse_json(output.stdout)
        assert isinstance(parsed, dict)
        resources = parsed["resources"]
        assert isinstance(resources, list)
        native = resources[0]
        assert isinstance(native, dict)
        parsed["resources"] = [
            {
                key: "another-resource" if key == field else value
                for key, value in native.items()
                if not (missing and key == field)
            }
        ]
        return ProcessOutput(0, json.dumps(parsed), "")

    [report] = _analyze(tmp_path, path, runner)
    assert report.completion is Completion.FAILED
    assert not report.diagnostics
    assert "resource identity" in report.issues[0].message


def test_wrong_schema_resource_identity_supersedes_schema_violation(tmp_path: Path) -> None:
    path = _receipt(tmp_path).path

    def runner(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        output = _native(argv, cwd=cwd)
        if argv[0] != "kubeconform" or "-strict" not in argv:
            return output
        return ProcessOutput(
            1,
            json.dumps(
                {
                    "resources": [
                        {
                            "filename": argv[-1],
                            "version": "v1",
                            "kind": "ConfigMap",
                            "name": "other",
                            "status": "statusInvalid",
                            "msg": "invalid other object",
                        }
                    ],
                    "summary": {"valid": 0, "invalid": 1, "errors": 0, "skipped": 0},
                }
            ),
            "",
        )

    [report] = _analyze(tmp_path, path, runner)
    assert report.completion is Completion.FAILED
    assert not report.diagnostics
    assert "resource identity" in report.issues[0].message


def _scalar_receipt(
    root: Path, *, name: str | bool, value: str | int | None, privileged: bool = False
) -> _ReceiptFixture:
    fixture = _receipt(root)
    directory = fixture.path.parent
    resource = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": "public-pod", "annotations": {"example.com/state": "Y"}},
        "spec": {
            "containers": [
                {
                    "name": "app",
                    "image": "public-example:1",
                    "securityContext": {
                        "allowPrivilegeEscalation": False,
                        "runAsNonRoot": True,
                        "privileged": privileged,
                    },
                    "env": [{"name": name, "value": value}],
                }
            ]
        },
    }
    _write(directory / "resource.yaml", json.dumps(resource))
    schema = {
        "type": "object",
        "properties": {
            "spec": {
                "type": "object",
                "properties": {
                    "containers": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "env": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {"name": {"type": "string"}, "value": {"type": "string"}},
                                    },
                                }
                            },
                        },
                    }
                },
            }
        },
    }
    _write(directory / "schema.json", json.dumps(schema))
    fixture.target["schema_bindings"] = {"v1/Pod": "schema.json"}
    _refresh_artifacts(fixture)
    return fixture


@pytest.mark.parametrize("value", ["Y", "N", "y", "n", "yes", "no", "true", "false", "001", "1e3", "2026-10-09", ""])
def test_native_prepared_resources_preserve_string_scalar_types(tmp_path: Path, value: str) -> None:
    fixture = _scalar_receipt(tmp_path, name="Y", value=value)
    original = (fixture.path.parent / "resource.yaml").read_bytes()
    reports = _analyze(tmp_path, fixture.path)
    assert reports[0].completion is Completion.COMPLETE
    assert not reports[0].diagnostics
    assert not reports[0].issues
    assert (fixture.path.parent / "resource.yaml").read_bytes() == original


def test_quoted_scalar_security_findings_keep_upstream_ownership(tmp_path: Path) -> None:
    fixture = _scalar_receipt(tmp_path, name="N", value="Y", privileged=True)
    reports = _analyze(tmp_path, fixture.path)
    assert reports[0].completion is Completion.COMPLETE
    findings = reports[0].diagnostics
    assert {finding.code for finding in findings} == {"privileged-container", "privilege-escalation-container"}
    assert len(findings) == 2
    assert all(finding.source == "kube-linter" and finding.location.path == "deploy.yaml" for finding in findings)
    assert all(finding.location.position is None for finding in findings)


@pytest.mark.parametrize(("name", "value"), [(True, "value"), ("APP", 42)])
def test_prepared_serialization_cannot_turn_invalid_scalar_types_into_strings(
    tmp_path: Path, name: str | bool, value: str | int
) -> None:
    fixture = _scalar_receipt(tmp_path, name=name, value=value)
    reports = _analyze(tmp_path, fixture.path)
    assert reports[0].completion is Completion.FAILED
    assert reports[0].issues


def test_prepared_null_value_retains_native_schema_diagnostic(tmp_path: Path) -> None:
    fixture = _scalar_receipt(tmp_path, name="APP", value=None)
    reports = _analyze(tmp_path, fixture.path)
    assert reports[0].completion is Completion.COMPLETE
    assert [finding.code for finding in reports[0].diagnostics] == ["schema"]


def test_prepared_yaml_date_scalar_retains_native_supported_behavior(tmp_path: Path) -> None:
    fixture = _scalar_receipt(tmp_path, name="APP", value="value")
    _write(
        fixture.path.parent / "resource.yaml",
        "apiVersion: v1\nkind: Pod\nmetadata:\n  name: public-pod\nspec:\n  containers:\n  - name: app\n"
        "    image: public-example:1\n    securityContext:\n      allowPrivilegeEscalation: false\n"
        "      runAsNonRoot: true\n    env:\n    - name: APP\n      value: 2026-10-09\n",
    )
    _refresh_artifacts(fixture)
    reports = _analyze(tmp_path, fixture.path)
    assert reports[0].completion is Completion.COMPLETE
    assert not reports[0].diagnostics
