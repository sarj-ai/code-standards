from __future__ import annotations

import json
from typing import TYPE_CHECKING

from pydantic import ValidationError
import pytest
from sarj_rule_contracts import RuleSelection, RuleSelector

from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.api import Standards
from sarj_standards.libs.adoption import configs, doctor, lifecycle, manifest, scaffold
from sarj_standards.libs.adoption.service import plan_init
from sarj_standards.libs.diagnostics import Completion, Severity, ToolReport, TrustMode
from sarj_standards.libs.linting import external, security_tools
from sarj_standards.libs.linting.external import ProcessOutput, analyze_external
from sarj_standards.libs.linting.process import ProcessRequest, RequestExecutor
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping
from tests.process_fakes import FakeProcessExecutor, LegacyProcessFake


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from pydantic import JsonValue


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _mapping(value: object) -> dict[object, object]:
    assert is_object_mapping(value)
    return value


def _checkov(
    path: Path, *, code: str = "CKV_GCP_41", resource: str = "google_project_iam_member.app"
) -> dict[str, JsonValue]:
    return {
        "check_type": "kubernetes" if code.startswith("CKV_K8S") else "terraform",
        "results": {
            "failed_checks": [
                {
                    "check_id": code,
                    "check_name": "Reviewed upstream security finding",
                    "check_result": {"result": "FAILED"},
                    "file_path": f"/{path.name}",
                    "file_abs_path": str(path),
                    "file_line_range": [1, 1],
                    "resource": resource,
                    "code_block": [[1, "sensitive source must not enter diagnostics"]],
                }
            ],
            "passed_checks": [],
            "skipped_checks": [],
            "parsing_errors": [],
        },
        "summary": {"checkov_version": "3.4.16", "parsing_errors": 0, "failed": 1},
    }


def _zizmor(path: Path) -> dict[str, JsonValue]:
    return {
        "version": "2.1.0",
        "runs": [
            {
                "tool": {"driver": {"name": "zizmor", "version": "1.33.1"}},
                "invocations": [{"executionSuccessful": True}],
                "results": [
                    {
                        "ruleId": "zizmor/template-injection",
                        "level": "error",
                        "message": {"text": "Template injection"},
                        "locations": [
                            {
                                "physicalLocation": {
                                    "artifactLocation": {"uri": path.as_uri()},
                                    "region": {"startLine": 1, "startColumn": 1},
                                }
                            }
                        ],
                    }
                ],
            }
        ],
    }


def _analyze(root: Path, path: Path, run: LegacyProcessFake, *capabilities: str) -> tuple[ToolReport, ...]:
    return analyze_external(
        [str(path)],
        root=root,
        trust=TrustMode.SAFE,
        runner=FakeProcessExecutor(run),
        capabilities=frozenset(capabilities),
    )


@pytest.mark.parametrize(
    ("audit", "severity"),
    [
        ("unpinned-uses", Severity.ERROR),
        ("excessive-permissions", Severity.ERROR),
        ("dangerous-triggers", Severity.WARNING),
    ],
)
def test_zizmor_blocks_only_calibrated_audits(tmp_path: Path, audit: str, severity: Severity) -> None:
    path = _write(tmp_path / "workflow.yml", "on: push\n")
    payload = json.dumps(_zizmor(path)).replace("zizmor/template-injection", f"zizmor/{audit}")

    assert security_tools.parse_zizmor(payload, root=tmp_path)[0].severity is severity


def test_pinned_commands_are_isolated_and_checks_are_offline() -> None:
    for tool, version in security_tools.VERSIONS.items():
        argv = security_tools.command(tool)
        assert "--no-config" in argv
        assert "--isolated" in argv
        assert "--offline" in argv
        assert argv[argv.index("--python") + 1] == "3.12"
        assert argv[argv.index("--from") + 1] == f"{tool}=={version}"
        assert "--offline" not in security_tools.command(tool, offline=False)


def test_checkov_normalizes_upstream_id_without_source_snippets(tmp_path: Path) -> None:
    path = _write(tmp_path / "main.tf", 'resource "google_project_iam_member" "app" {}\n')
    [item] = security_tools.parse_checkov(json.dumps(_checkov(path)), root=tmp_path)
    assert (item.code, item.rule_id, item.source, item.severity, item.location.path) == (
        "CKV_GCP_41",
        "CKV_GCP_41",
        "checkov",
        Severity.WARNING,
        "main.tf",
    )
    assert "sensitive source" not in json.dumps(item.as_dict())


def test_zizmor_preserves_upstream_identity_and_decodes_local_uri(tmp_path: Path) -> None:
    path = _write(tmp_path / "workflow space.yml", "on: push\n")
    item = security_tools.parse_zizmor(json.dumps(_zizmor(path)), root=tmp_path)[0]
    assert (item.source, item.code, item.severity, item.location.path) == (
        "zizmor",
        "template-injection",
        Severity.ERROR,
        path.name,
    )


@pytest.mark.parametrize("failure", ["parsing-errors", "version", "outside", "unsupported-check", "line", "unknown"])
def test_checkov_rejects_incomplete_or_invalid_reports(tmp_path: Path, failure: str) -> None:
    path = _write(tmp_path / "main.tf", "resource {}\n")
    report = _checkov(path)
    results = report["results"]
    assert isinstance(results, dict)
    findings = results["failed_checks"]
    assert isinstance(findings, list)
    finding = _mapping(findings[0])
    match failure:
        case "parsing-errors":
            results["parsing_errors"] = ["main.tf"]
        case "version":
            report["summary"] = {"checkov_version": "unexpected", "parsing_errors": 0, "failed": 1}
        case "outside":
            finding["file_abs_path"] = str(tmp_path.parent / "outside.tf")
        case "unsupported-check":
            finding["check_id"] = "CKV_GCP_999"
        case "line":
            finding["file_line_range"] = [0, 1]
        case _:
            finding["check_result"] = {"result": "UNKNOWN"}
    with pytest.raises((ValueError, ValidationError)):
        security_tools.parse_checkov(json.dumps(report), root=tmp_path)


@pytest.mark.parametrize("payload", ["", "{}", "[]", '{"check_type":"terraform"}', "invalid"])
def test_checkov_malformed_or_empty_payload_never_passes(tmp_path: Path, payload: str) -> None:
    with pytest.raises((ValueError, ValidationError)):
        security_tools.parse_checkov(payload, root=tmp_path)


def _empty_checkov_summary() -> dict[str, JsonValue]:
    return {
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "parsing_errors": 0,
        "resource_count": 0,
        "checkov_version": "3.4.16",
    }


def test_checkov_version_attested_zero_summary_is_a_complete_empty_scan(tmp_path: Path) -> None:
    assert security_tools.parse_checkov(json.dumps(_empty_checkov_summary()), root=tmp_path) == ()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("passed", 1),
        ("failed", 1),
        ("skipped", 1),
        ("parsing_errors", 1),
        ("resource_count", 1),
        ("passed", False),
        ("passed", "0"),
        ("checkov_version", "wrong"),
        ("failed_checks", []),
    ],
)
def test_checkov_bare_summary_never_hides_findings_errors_or_unattested_data(
    tmp_path: Path, key: str, value: JsonValue
) -> None:
    summary = _empty_checkov_summary()
    summary[key] = value
    with pytest.raises((ValueError, ValidationError)):
        security_tools.parse_checkov(json.dumps(summary), root=tmp_path)


def test_checkov_bare_summary_requires_all_scan_counters(tmp_path: Path) -> None:
    summary = {key: value for key, value in _empty_checkov_summary().items() if key != "resource_count"}
    with pytest.raises((ValueError, ValidationError)):
        security_tools.parse_checkov(json.dumps(summary), root=tmp_path)


@pytest.mark.parametrize("failure", ["version", "incomplete", "remote-uri", "outside", "line", "unknown-audit"])
def test_zizmor_rejects_incomplete_or_invalid_reports(tmp_path: Path, failure: str) -> None:
    path = _write(tmp_path / "workflow.yml", "on: push\n")
    report = _zizmor(path)
    runs = report["runs"]
    assert isinstance(runs, list)
    run = _mapping(runs[0])
    match failure:
        case "version":
            _mapping(_mapping(run["tool"])["driver"])["version"] = "unexpected"
        case "incomplete":
            invocations = run["invocations"]
            assert is_object_list(invocations)
            _mapping(invocations[0])["executionSuccessful"] = False
        case "unknown-audit":
            results = run["results"]
            assert is_object_list(results)
            _mapping(results[0])["ruleId"] = "zizmor/future-audit"
        case _:
            results = run["results"]
            assert is_object_list(results)
            locations = _mapping(results[0])["locations"]
            assert is_object_list(locations)
            physical = _mapping(_mapping(locations[0])["physicalLocation"])
            match failure:
                case "remote-uri":
                    _mapping(physical["artifactLocation"])["uri"] = "https://example.invalid/workflow.yml"
                case "outside":
                    _mapping(physical["artifactLocation"])["uri"] = (tmp_path.parent / "outside.yml").as_uri()
                case _:
                    _mapping(physical["region"])["startLine"] = True
    with pytest.raises((ValueError, ValidationError)):
        security_tools.parse_zizmor(json.dumps(report), root=tmp_path)


@pytest.mark.parametrize("image", ['"${IMAGE}"', '"{{ IMAGE }}"'])
def test_image_template_defer_is_informational_and_resource_scoped(tmp_path: Path, image: str) -> None:
    path = _write(
        tmp_path / "pod.yml",
        f"apiVersion: v1\nkind: Pod\nmetadata:\n  name: app\nspec:\n  containers:\n    - image: {image}\n",
    )
    report = _checkov(path, code="CKV_K8S_43", resource="Pod.default.app")
    item = security_tools.parse_checkov(json.dumps(report), root=tmp_path)[0]
    assert item.severity is Severity.INFO
    assert "rendered artifact" in item.notes[0]
    other = _checkov(path, code="CKV_K8S_43", resource="Pod.default.other")
    assert security_tools.parse_checkov(json.dumps(other), root=tmp_path)[0].severity is Severity.WARNING
    resources = _checkov(path, code="CKV_K8S_10", resource="Pod.default.app")
    assert security_tools.parse_checkov(json.dumps(resources), root=tmp_path)[0].severity is Severity.WARNING


def test_a_bucket_that_can_become_public_is_reported(tmp_path: Path) -> None:
    path = _write(tmp_path / "main.tf", 'resource "google_storage_bucket" "uploads" {\n  name = "uploads"\n}\n')
    report = _checkov(path, code="CKV_GCP_114", resource="google_storage_bucket.uploads")
    assert security_tools.parse_checkov(json.dumps(report), root=tmp_path)[0].severity is Severity.WARNING


@pytest.mark.parametrize(
    ("code", "severity"),
    [
        ("CKV_K8S_16", Severity.ERROR),
        ("CKV_K8S_17", Severity.ERROR),
        ("CKV_K8S_18", Severity.ERROR),
        ("CKV_K8S_27", Severity.ERROR),
        ("CKV_K8S_39", Severity.ERROR),
        ("CKV_K8S_31", Severity.WARNING),
    ],
)
def test_host_access_is_an_error(tmp_path: Path, code: str, severity: Severity) -> None:
    path = _write(tmp_path / "pod.yml", _workload())
    report = _checkov(path, code=code, resource="Job.default.app")
    assert security_tools.parse_checkov(json.dumps(report), root=tmp_path)[0].severity is severity


@pytest.mark.parametrize(
    ("resource", "source"),
    [
        (
            "Pod.team.app",
            (
                "apiVersion: v1\nkind: Pod\nmetadata: {name: app, namespace: team}\n"
                "spec:\n  hostNetwork: true\n  containers: [{name: web, image: web:1}]\n"
            ),
        ),
        (
            "Deployment.team.app",
            (
                "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: app, namespace: team}\n"
                "spec:\n  template:\n    spec:\n      hostNetwork: true\n"
                "      containers: [{name: web, image: web:1}]\n"
            ),
        ),
        (
            "CronJob.team.app",
            (
                "apiVersion: batch/v1\nkind: CronJob\nmetadata: {name: app, namespace: team}\n"
                "spec:\n  jobTemplate:\n    spec:\n      template:\n        spec:\n"
                "          hostNetwork: true\n          containers: [{name: job, image: job:1}]\n"
            ),
        ),
        (
            "Deployment.team.app",
            (
                "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: app, namespace: team}\n"
                "spec:\n  template:\n    spec:\n      hostNetwork: true\n      containers: [{name: web}]\n"
            ),
        ),
    ],
    ids=["pod", "deployment", "cronjob", "merge-patch"],
)
def test_host_network_blocks_stable_kubernetes_workloads(tmp_path: Path, resource: str, source: str) -> None:
    path = _write(tmp_path / "workload.yaml", source)

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert "CKV_K8S_19" in argv[argv.index("--check") + 1].split(",")
        return ProcessOutput(1, json.dumps(_checkov(path, code="CKV_K8S_19", resource=resource)), "")

    (result,) = _analyze(tmp_path, path, run, "checkov")
    (finding,) = result.diagnostics
    assert finding.code == "CKV_K8S_19"
    assert finding.severity is Severity.ERROR
    assert finding.help is not None
    assert "hostNetwork" in finding.help
    assert "Service" in finding.help


@pytest.mark.parametrize(
    ("api", "value"),
    [
        ("batch/v1", "false"),
        ("batch/v1", "null"),
        ("batch/v1", '"false"'),
        ("batch/v1", '"${HOST_NETWORK}"'),
        ("batch/v1", "1"),
        ("run.googleapis.com/v1", "true"),
    ],
)
def test_host_network_requires_literal_true_on_reported_kubernetes_workload(
    tmp_path: Path, api: str, value: str
) -> None:
    job = _workload(api).replace("      containers:", f"      hostNetwork: {value}\n      containers:")
    other = (
        _workload()
        .replace("name: app", "name: other")
        .replace("      containers:", "      hostNetwork: true\n      containers:")
    )
    path = _write(tmp_path / "jobs.yaml", f"{job}---\n{other}")
    report = _checkov(path, code="CKV_K8S_19", resource="Job.default.app")

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert "checkov" in argv
        return ProcessOutput(1, json.dumps(report), "")

    (result,) = _analyze(tmp_path, path, run, "checkov")
    assert result.completion is Completion.COMPLETE
    assert not result.diagnostics


@pytest.mark.parametrize(
    ("code", "resource", "help_needle", "source"),
    [
        (
            "CKV_K8S_155",
            "ClusterRole.default.webhook-mgr",
            "webhook",
            (
                "apiVersion: rbac.authorization.k8s.io/v1\nkind: ClusterRole\n"
                "metadata: {name: webhook-mgr}\nrules:\n"
                "  - apiGroups: ['']\n    resources: [pods]\n    verbs: [get]\n"
                "  - apiGroups: [admissionregistration.k8s.io]\n"
                "    resources: [validatingwebhookconfigurations]\n    verbs: [patch]\n"
            ),
        ),
        (
            "CKV_K8S_156",
            "ClusterRole.default.csr-approver",
            "certificatesigningrequests/approval",
            (
                "apiVersion: rbac.authorization.k8s.io/v1\nkind: ClusterRole\n"
                "metadata: {name: csr-approver}\nrules:\n"
                "  - apiGroups: [certificates.k8s.io]\n"
                "    resources: ['*/approval']\n    verbs: [update]\n"
                "  - apiGroups: [certificates.k8s.io]\n"
                "    resources: [signers]\n    verbs: [approve]\n"
            ),
        ),
        (
            "CKV_K8S_158",
            "Role.team.role-escalator",
            "escalate",
            (
                "apiVersion: rbac.authorization.k8s.io/v1\nkind: Role\n"
                "metadata: {name: role-escalator, namespace: team}\nrules:\n"
                "  - apiGroups: ['']\n    resources: [pods]\n    verbs: [get]\n"
                "  - apiGroups: [rbac.authorization.k8s.io]\n"
                "    resources: [roles]\n    verbs: [escalate]\n"
            ),
        ),
        (
            "CKV_K8S_158",
            "ClusterRole.default.listed-escalator",
            "escalate",
            (
                "apiVersion: v1\nkind: List\nitems:\n"
                "  - apiVersion: rbac.authorization.k8s.io/v1\n    kind: ClusterRole\n"
                "    metadata: {name: listed-escalator}\n    rules:\n"
                "      - apiGroups: [rbac.authorization.k8s.io]\n"
                "        resources: [clusterroles]\n        verbs: [escalate]\n"
            ),
        ),
        (
            "CKV_K8S_155",
            "ClusterRole.default.wildcard-admin",
            "webhook",
            (
                "apiVersion: rbac.authorization.k8s.io/v1\nkind: ClusterRole\n"
                "metadata: {name: wildcard-admin}\nrules:\n"
                "  - apiGroups: ['*']\n    resources: ['*']\n    verbs: ['*']\n"
            ),
        ),
        (
            "CKV_K8S_158",
            "Role.team.mixed-list-entries",
            "escalate",
            (
                "apiVersion: rbac.authorization.k8s.io/v1\nkind: Role\n"
                "metadata: {name: mixed-list-entries, namespace: team}\nrules:\n"
                "  - apiGroups: [rbac.authorization.k8s.io]\n"
                "    resources: [[roles], roles]\n    verbs: [true, [escalate], escalate]\n"
            ),
        ),
    ],
    ids=[
        "webhooks",
        "csr-split-wildcard-subresource",
        "role-escalate",
        "listed-clusterrole-escalate",
        "wildcard-admin",
        "mixed-list-entries",
    ],
)
def test_rbac_privilege_escalation_blocks_stable_kubernetes_roles(
    tmp_path: Path, code: str, resource: str, help_needle: str, source: str
) -> None:
    path = _write(tmp_path / "rbac.yaml", source)

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert code in argv[argv.index("--check") + 1].split(",")
        return ProcessOutput(1, json.dumps(_checkov(path, code=code, resource=resource)), "")

    (result,) = _analyze(tmp_path, path, run, "checkov")
    (finding,) = result.diagnostics
    assert finding.code == code
    assert finding.severity is Severity.ERROR
    assert finding.help is not None
    assert help_needle in finding.help


@pytest.mark.parametrize(
    ("code", "resource", "source"),
    [
        (
            "CKV_K8S_155",
            "ClusterRole.default.custom-role",
            (
                "apiVersion: custom.example.com/v1\nkind: ClusterRole\n"
                "metadata: {name: custom-role}\nrules:\n"
                "  - apiGroups: [admissionregistration.k8s.io]\n"
                "    resources: [mutatingwebhookconfigurations]\n    verbs: [create]\n"
            ),
        ),
        (
            "CKV_K8S_155",
            "Role.team.namespaced-webhooks",
            (
                "apiVersion: rbac.authorization.k8s.io/v1\nkind: Role\n"
                "metadata: {name: namespaced-webhooks, namespace: team}\nrules:\n"
                "  - apiGroups: [admissionregistration.k8s.io]\n"
                "    resources: [mutatingwebhookconfigurations]\n    verbs: [create]\n"
            ),
        ),
        (
            "CKV_K8S_156",
            "ClusterRole.default.csr-only-approval",
            (
                "apiVersion: rbac.authorization.k8s.io/v1\nkind: ClusterRole\n"
                "metadata: {name: csr-only-approval}\nrules:\n"
                "  - apiGroups: [certificates.k8s.io]\n"
                "    resources: [certificatesigningrequests/approval]\n    verbs: [update]\n"
            ),
        ),
        (
            "CKV_K8S_156",
            "ClusterRole.default.csr-only-signers",
            (
                "apiVersion: rbac.authorization.k8s.io/v1\nkind: ClusterRole\n"
                "metadata: {name: csr-only-signers}\nrules:\n"
                "  - apiGroups: [certificates.k8s.io]\n"
                "    resources: [signers]\n    verbs: [approve]\n"
            ),
        ),
        (
            "CKV_K8S_158",
            "Role.team.string-verbs",
            (
                "apiVersion: rbac.authorization.k8s.io/v1\nkind: Role\n"
                "metadata: {name: string-verbs, namespace: team}\nrules:\n"
                "  - apiGroups: [rbac.authorization.k8s.io]\n"
                "    resources: [roles]\n    verbs: 'get *'\n"
            ),
        ),
        (
            "CKV_K8S_158",
            "ClusterRole.default.beta-role",
            (
                "apiVersion: rbac.authorization.k8s.io/v1beta1\nkind: ClusterRole\n"
                "metadata: {name: beta-role}\nrules:\n"
                "  - apiGroups: [rbac.authorization.k8s.io]\n"
                "    resources: [clusterroles]\n    verbs: [escalate]\n"
            ),
        ),
        (
            "CKV_K8S_158",
            "Role.team.safe-role",
            (
                "apiVersion: rbac.authorization.k8s.io/v1\nkind: Role\n"
                "metadata: {name: safe-role, namespace: team}\nrules:\n"
                "  - apiGroups: [rbac.authorization.k8s.io]\n"
                "    resources: [roles]\n    verbs: [get, list]\n"
                "---\napiVersion: rbac.authorization.k8s.io/v1\nkind: Role\n"
                "metadata: {name: other-role, namespace: team}\nrules:\n"
                "  - apiGroups: [rbac.authorization.k8s.io]\n"
                "    resources: [roles]\n    verbs: [escalate]\n"
            ),
        ),
    ],
    ids=[
        "crd-clusterrole",
        "namespaced-webhooks",
        "csr-half-grant",
        "csr-only-signers",
        "non-list-verbs",
        "beta-rbac",
        "other-doc-isolated",
    ],
)
def test_rbac_privilege_escalation_skips_non_matching_or_non_rbac_resources(
    tmp_path: Path, code: str, resource: str, source: str
) -> None:
    path = _write(tmp_path / "rbac.yaml", source)
    report = _checkov(path, code=code, resource=resource)

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert "checkov" in argv
        return ProcessOutput(1, json.dumps(report), "")

    (result,) = _analyze(tmp_path, path, run, "checkov")
    assert result.completion is Completion.COMPLETE
    assert not result.diagnostics


@pytest.mark.parametrize("field", ["containers", "initContainers"])
def test_extra_capabilities_after_a_low_port_exception(tmp_path: Path, field: str) -> None:
    path = _write(
        tmp_path / "pod.yaml",
        "apiVersion: v1\nkind: Pod\nmetadata: {name: app, namespace: team}\nspec:\n"
        "  containers:\n    - name: web\n      image: web:1\n"
        "      securityContext: {capabilities: {add: [NET_BIND_SERVICE]}}\n"
        + ("  initContainers:\n" if field == "initContainers" else "")
        + "    - name: helper\n      image: helper:1\n"
        "      securityContext: {capabilities: {drop: [ALL], add: [NET_BIND_SERVICE, NET_RAW]}}\n",
    )

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert "CKV_K8S_25" in argv[argv.index("--check") + 1].split(",")
        return ProcessOutput(1, json.dumps(_checkov(path, code="CKV_K8S_25", resource="Pod.team.app")), "")

    (result,) = _analyze(tmp_path, path, run, "checkov")
    (finding,) = result.diagnostics
    assert finding.severity is Severity.ERROR
    assert finding.help is not None
    assert "NET_BIND_SERVICE" in finding.help


@pytest.mark.parametrize(
    ("api", "os_name", "added"),
    [
        ("batch/v1", "linux", "[NET_BIND_SERVICE]"),
        ("batch/v1", "linux", "[SYS_ADMIN]"),
        ("batch/v1", "linux", '["${CAP}"]'),
        ("batch/v1", "linux", "null"),
        ("batch/v1", "windows", "[NET_RAW]"),
        ("run.googleapis.com/v1", "linux", "[NET_RAW]"),
    ],
)
def test_only_extra_linux_capabilities_on_the_reported_workload_fail(
    tmp_path: Path, api: str, os_name: str, added: str
) -> None:
    job = _workload(api, f"securityContext: {{capabilities: {{add: {added}}}}}").replace(
        "      containers:", f"      os: {{name: {os_name}}}\n      containers:"
    )
    other = _workload(container="securityContext: {capabilities: {add: [NET_RAW]}}").replace("name: app", "name: other")
    path = _write(tmp_path / "jobs.yaml", f"{job}---\n{other}")
    report = _checkov(path, code="CKV_K8S_25", resource="Job.default.app")

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert "checkov" in argv
        return ProcessOutput(1, json.dumps(report), "")

    (result,) = _analyze(tmp_path, path, run, "checkov")
    assert result.completion is Completion.COMPLETE
    assert not result.diagnostics


@pytest.mark.parametrize("field", ["containers", "initContainers"])
def test_host_port_blocks_even_after_a_zero_port(tmp_path: Path, field: str) -> None:
    main = "  containers: [{name: main, image: main:1}]\n" if field == "initContainers" else ""
    path = _write(
        tmp_path / "pod.yaml",
        f"apiVersion: v1\nkind: Pod\nmetadata: {{name: app, namespace: team}}\nspec:\n{main}"
        f"  {field}:\n    - name: app\n      image: app:1\n      ports:\n"
        "        - {containerPort: 80, hostPort: 0}\n        - {containerPort: 81, hostPort: 8081}\n",
    )

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert "CKV_K8S_26" in argv[argv.index("--check") + 1].split(",")
        return ProcessOutput(1, json.dumps(_checkov(path, code="CKV_K8S_26", resource="Pod.team.app")), "")

    (result,) = _analyze(tmp_path, path, run, "checkov")
    (finding,) = result.diagnostics
    assert finding.severity is Severity.ERROR
    assert finding.help is not None
    assert "Service" in finding.help


@pytest.mark.parametrize(
    ("api", "port"),
    [("batch/v1", "0"), ("batch/v1", "null"), ("batch/v1", '"${PORT}"'), ("run.googleapis.com/v1", "8080")],
)
def test_host_port_requires_a_positive_port_on_the_reported_kubernetes_workload(
    tmp_path: Path, api: str, port: str
) -> None:
    job = _workload(api, f"ports: [{{containerPort: 80, hostPort: {port}}}]")
    other = _workload(container="ports: [{containerPort: 80, hostPort: 8080}]").replace("name: app", "name: other")
    path = _write(tmp_path / "jobs.yaml", f"{job}---\n{other}")
    report = _checkov(path, code="CKV_K8S_26", resource="Job.default.app")

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert "checkov" in argv
        return ProcessOutput(1, json.dumps(report), "")

    (result,) = _analyze(tmp_path, path, run, "checkov")
    assert result.completion is Completion.COMPLETE
    assert not result.diagnostics


def test_checkov_exit_one_still_requires_a_finding(tmp_path: Path) -> None:
    path = _write(tmp_path / "job.yaml", _workload())

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert "checkov" in argv
        return ProcessOutput(1, json.dumps(_empty_checkov_summary()), "")

    (result,) = _analyze(tmp_path, path, run, "checkov")
    assert result.completion is Completion.FAILED
    assert result.issues


@pytest.mark.parametrize(
    ("framework", "resource", "filename", "source"),
    [
        (
            "kubernetes",
            "RoleBinding.team.reader",
            "access.yaml",
            (
                "apiVersion: rbac.authorization.k8s.io/v1\nkind: RoleBinding\n"
                "metadata: {name: reader, namespace: team}\n"
                "roleRef: {apiGroup: rbac.authorization.k8s.io, kind: Role, name: reader}\n"
                "subjects: [{kind: ServiceAccount, name: default, namespace: team}]\n"
            ),
        ),
        (
            "terraform",
            "kubernetes_cluster_role_binding_v1.reader",
            "main.tf",
            (
                'resource "kubernetes_cluster_role_binding_v1" "reader" {\n'
                '  metadata { name = "reader" }\n'
                '  role_ref {\n    api_group = "rbac.authorization.k8s.io"\n'
                '    kind = "ClusterRole"\n    name = "reader"\n  }\n'
                '  subject {\n    kind = "ServiceAccount"\n    name = "default"\n    namespace = "team"\n  }\n}\n'
            ),
        ),
    ],
)
def test_default_service_account_bindings_are_blocked(
    tmp_path: Path, framework: str, resource: str, filename: str, source: str
) -> None:
    path = _write(tmp_path / filename, source)

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert argv[argv.index("--framework") + 1] == framework
        assert "CKV_K8S_42" in argv[argv.index("--check") + 1].split(",")
        report = _checkov(path, code="CKV_K8S_42", resource=resource)
        report["check_type"] = framework
        return ProcessOutput(1, json.dumps(report), "")

    (result,) = _analyze(tmp_path, path, run, "checkov")
    (finding,) = result.diagnostics
    assert finding.code == "CKV_K8S_42"
    assert finding.severity is Severity.ERROR
    assert finding.help is not None
    assert "dedicated ServiceAccount" in finding.help


@pytest.mark.parametrize("kind", ["Role", "ClusterRole"])
def test_wildcard_permissions_are_an_error(tmp_path: Path, kind: str) -> None:
    path = _write(
        tmp_path / "access.yaml",
        f"apiVersion: rbac.authorization.k8s.io/v1\nkind: {kind}\nmetadata:\n  name: reader\n"
        'rules:\n  - apiGroups: [""]\n    resources: ["*"]\n    verbs: [get]\n',
    )
    report = _checkov(path, code="CKV_K8S_49", resource=f"{kind}.default.reader")
    (finding,) = security_tools.parse_checkov(json.dumps(report), root=tmp_path)
    assert finding.severity is Severity.ERROR


def test_terraform_wildcard_permissions_are_an_error(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "main.tf",
        'resource "kubernetes_role_v1" "reader" {\n'
        '  metadata { name = "reader" }\n'
        '  rule {\n    api_groups = [""]\n    resources = ["*"]\n    verbs = ["get"]\n  }\n}\n',
    )
    report = _checkov(path, code="CKV_K8S_49", resource="kubernetes_role_v1.reader")
    report["check_type"] = "terraform"
    (finding,) = security_tools.parse_checkov(json.dumps(report), root=tmp_path)
    assert finding.severity is Severity.ERROR


def _workload(api: str = "batch/v1", container: str = "image: app:1") -> str:
    return (
        f"apiVersion: {api}\nkind: Job\nmetadata:\n  name: app\n"
        f"spec:\n  template:\n    spec:\n      containers:\n        - {container}\n"
    )


@pytest.mark.parametrize("code", ["CKV_K8S_20", "CKV_K8S_30", "CKV_K8S_31", "CKV_K8S_37"])
@pytest.mark.parametrize(
    ("source", "reported"),
    [
        (_workload(), 1),
        (_workload(container="name: app"), 0),
        (_workload(api="run.googleapis.com/v1"), 0),
        (_workload().replace("name: app", "name: other"), 1),
    ],
    ids=["pod", "merge-patch", "cloud-run", "unmatched-resource"],
)
def test_pod_hardening_ignores_merge_patches_and_cloud_run(
    tmp_path: Path, code: str, source: str, reported: int
) -> None:
    path = _write(tmp_path / "job.yml", source)
    report = _checkov(path, code=code, resource="Job.default.app")
    assert len(security_tools.parse_checkov(json.dumps(report), root=tmp_path)) == reported


@pytest.mark.parametrize("field", ["containers", "initContainers"])
@pytest.mark.parametrize(
    ("code", "context", "remedy"),
    [
        ("CKV_K8S_20", "{allowPrivilegeEscalation: true}", "allowPrivilegeEscalation"),
        ("CKV_K8S_20", "{capabilities: {drop: [ALL]}}", "allowPrivilegeEscalation"),
        ("CKV_K8S_37", "{allowPrivilegeEscalation: false}", "[ALL]"),
        ("CKV_K8S_37", "{capabilities: {drop: [NET_RAW]}}", "[ALL]"),
    ],
)
def test_linux_container_errors_include_the_remedy(
    tmp_path: Path, field: str, code: str, context: str, remedy: str
) -> None:
    path = _write(
        tmp_path / "pod.yaml",
        "apiVersion: v1\nkind: Pod\nmetadata: {name: app}\nspec:\n"
        "  containers:\n    - name: web\n      image: web:1\n"
        "      securityContext: {allowPrivilegeEscalation: false, capabilities: {drop: [ALL]}}\n"
        + ("  initContainers:\n" if field == "initContainers" else "")
        + f"    - name: helper\n      image: helper:1\n      securityContext: {context}\n",
    )
    report = _checkov(path, code=code, resource="Pod.default.app")
    (finding,) = security_tools.parse_checkov(json.dumps(report), root=tmp_path)
    assert finding.severity is Severity.ERROR
    assert finding.help is not None
    assert remedy in finding.help


@pytest.mark.parametrize(
    ("pod", "helper", "severity"),
    [
        ("null", "null", Severity.ERROR),
        ("{type: RuntimeDefault}", "{type: Unconfined}", Severity.ERROR),
        ("{type: Unconfined}", "null", Severity.ERROR),
        ("null", "{type: RuntimeDefault}", Severity.WARNING),
        ("{type: RuntimeDefault}", "null", Severity.WARNING),
        ("{type: Localhost, localhostProfile: profiles/app.json}", "null", Severity.WARNING),
        ("null", '{type: "${PROFILE}"}', Severity.WARNING),
        ('"${PROFILE}"', "null", Severity.WARNING),
    ],
)
def test_cronjob_seccomp_errors_require_an_unprotected_container(
    tmp_path: Path, pod: str, helper: str, severity: Severity
) -> None:
    path = _write(
        tmp_path / "cron.yaml",
        "apiVersion: batch/v1\nkind: CronJob\nmetadata: {name: app}\nspec:\n"
        "  schedule: '@daily'\n  jobTemplate:\n    spec:\n      template:\n        spec:\n"
        "          restartPolicy: Never\n"
        f"          securityContext: {{seccompProfile: {pod}}}\n"
        "          containers:\n            - name: app\n              image: app:1\n"
        "              securityContext: {seccompProfile: {type: RuntimeDefault}}\n"
        "          initContainers:\n            - name: helper\n              image: helper:1\n"
        f"              securityContext: {{seccompProfile: {helper}}}\n",
    )
    report = _checkov(path, code="CKV_K8S_31", resource="CronJob.default.app")
    (finding,) = security_tools.parse_checkov(json.dumps(report), root=tmp_path)
    assert finding.severity is severity
    assert finding.help is not None
    assert "RuntimeDefault" in finding.help


@pytest.mark.parametrize("code", ["CKV_K8S_20", "CKV_K8S_31", "CKV_K8S_37"])
@pytest.mark.parametrize(
    ("api", "os_name", "restart", "container", "severity"),
    [
        ("batch/v1", "linux", "Never", "image: app:1", Severity.ERROR),
        ("batch/v1", "linux", "OnFailure", "image: app:1", Severity.ERROR),
        ("batch/v1", "windows", "Never", "image: app:1", Severity.WARNING),
        ("batch/v1", '"${OS}"', "Never", "image: app:1", Severity.WARNING),
        ("batch/v1", "linux", "null", "image: app:1", Severity.WARNING),
        ("custom.example/v1", "linux", "Never", "image: app:1", Severity.WARNING),
        ("batch/v1", "linux", "Never", 'image: app:1, securityContext: "${CONTEXT}"', Severity.WARNING),
    ],
)
def test_container_errors_require_an_applicable_linux_workload(
    tmp_path: Path, *, code: str, api: str, os_name: str, restart: str, container: str, severity: Severity
) -> None:
    source = _workload(api, f"{{name: main, {container}}}").replace(
        "      containers:", f"      restartPolicy: {restart}\n      os: {{name: {os_name}}}\n      containers:"
    )
    path = _write(tmp_path / "job.yaml", source)
    report = _checkov(path, code=code, resource="Job.default.app")
    (finding,) = security_tools.parse_checkov(json.dumps(report), root=tmp_path)
    assert finding.severity is severity


@pytest.mark.parametrize("code", ["CKV_K8S_20", "CKV_K8S_31", "CKV_K8S_37"])
def test_ambiguous_job_name_across_api_groups_stays_advisory(tmp_path: Path, code: str) -> None:
    job = _workload().replace("      containers:", "      restartPolicy: Never\n      containers:")
    path = _write(tmp_path / "jobs.yaml", job + "---\n" + _workload("run.googleapis.com/v1"))
    report = _checkov(path, code=code, resource="Job.default.app")
    (finding,) = security_tools.parse_checkov(json.dumps(report), root=tmp_path)
    assert finding.severity is Severity.WARNING


@pytest.mark.parametrize("code", ["CKV_K8S_20", "CKV_K8S_31", "CKV_K8S_37"])
def test_deployment_image_patch_stays_advisory_beside_full_workload(tmp_path: Path, code: str) -> None:
    patch = (
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: patch}\nspec:\n"
        "  template:\n    spec:\n      containers: [{name: worker, image: worker:1}]\n"
    )
    full = patch.replace("name: patch", "name: full").replace(
        "  template:", "  selector: {matchLabels: {app: worker}}\n  template:\n    metadata: {labels: {app: worker}}"
    )
    cleared = patch.replace("name: patch", "name: cleared").replace("  template:", "  selector: null\n  template:")
    path = _write(tmp_path / "deploy.yaml", f"{patch}---\n{cleared}---\n{full}")
    reports = [
        _checkov(path, code=code, resource=f"Deployment.default.{name}") for name in ("patch", "cleared", "full")
    ]
    findings = security_tools.parse_checkov(json.dumps(reports), root=tmp_path)
    assert [d.severity for d in findings] == [Severity.WARNING, Severity.WARNING, Severity.ERROR]


@pytest.mark.parametrize("code", ["CKV_K8S_10", "CKV_K8S_12", "CKV_K8S_13", "CKV_K8S_43"])
@pytest.mark.parametrize(
    ("api", "container", "reported"), [("batch/v1", "name: app", 0), ("run.googleapis.com/v1", "image: app:1", 1)]
)
def test_resources_and_digest_ignore_merge_patches_but_not_cloud_run(
    tmp_path: Path, code: str, api: str, container: str, reported: int
) -> None:
    path = _write(tmp_path / "job.yml", _workload(api=api, container=container))
    report = _checkov(path, code=code, resource="Job.default.app")
    assert len(security_tools.parse_checkov(json.dumps(report), root=tmp_path)) == reported


@pytest.mark.parametrize(
    ("pod", "container"),
    [
        ("{}", "{}"),
        ("{runAsNonRoot: true}", "{runAsNonRoot: false}"),
        ("{runAsUser: 1000}", "{runAsUser: 0}"),
        ("{runAsNonRoot: true, runAsUser: 1000}", "{runAsNonRoot: false, runAsUser: 0}"),
    ],
)
def test_root_check_blocks_unprotected_regular_containers(tmp_path: Path, pod: str, container: str) -> None:
    path = _write(
        tmp_path / "pod.yaml",
        "apiVersion: v1\nkind: Pod\nmetadata: {name: app}\nspec:\n"
        f"  securityContext: {pod}\n  containers:\n"
        "    - {name: web, image: web:1, securityContext: {runAsNonRoot: true}}\n"
        f"    - name: helper\n      image: helper:1\n      securityContext: {container}\n",
    )

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert "CKV_K8S_23" in argv[argv.index("--check") + 1].split(",")
        return ProcessOutput(1, json.dumps(_checkov(path, code="CKV_K8S_23", resource="Pod.default.app")), "")

    (result,) = _analyze(tmp_path, path, run, "checkov")
    (finding,) = result.diagnostics
    assert finding.code == "CKV_K8S_23"
    assert finding.severity is Severity.ERROR
    assert finding.help is not None
    assert "runAsNonRoot" in finding.help


@pytest.mark.parametrize(
    ("pod", "container"),
    [
        ("{runAsNonRoot: true}", "{runAsNonRoot: null}"),
        ("{runAsNonRoot: true, runAsUser: 1000}", "{runAsNonRoot: false}"),
        ("{runAsUser: 1000}", "{runAsUser: null}"),
        ("{runAsUser: 0}", "{runAsUser: 1000}"),
        ("{}", "{runAsNonRoot: true}"),
        ("{}", '{runAsUser: "${UID}"}'),
        ('"${CONTEXT}"', "{}"),
        ("{}", '"${CONTEXT}"'),
    ],
)
def test_root_check_resolves_pod_defaults_per_field(tmp_path: Path, pod: str, container: str) -> None:
    path = _write(
        tmp_path / "pod.yaml",
        "apiVersion: v1\nkind: Pod\nmetadata: {name: app}\nspec:\n"
        f"  securityContext: {pod}\n  containers:\n"
        f"    - name: web\n      image: web:1\n      securityContext: {container}\n",
    )
    result = _patch_scan(tmp_path, path, _checkov(path, code="CKV_K8S_23", resource="Pod.default.app"))
    assert result.completion is Completion.COMPLETE
    assert not result.diagnostics


@pytest.mark.parametrize(
    ("api", "fields", "container", "reported"),
    [
        ("batch/v1", "restartPolicy: Never", "image: web:1", 1),
        ("batch/v1", "restartPolicy: Never", "name: web", 0),
        ("batch/v1", "restartPolicy: Never, os: {name: windows}", "image: web:1", 0),
        ("batch/v1", "restartPolicy: Never, nodeSelector: {kubernetes.io/os: windows}", "image: web:1", 0),
        (
            "batch/v1",
            "restartPolicy: Never, initContainers: [{image: init:1}]",
            "securityContext: {runAsUser: 1}, image: web:1",
            0,
        ),
        ("batch/v1", "restartPolicy: null", "image: web:1", 0),
        ("run.googleapis.com/v1", "restartPolicy: Never", "image: web:1", 0),
    ],
)
def test_root_check_scope(tmp_path: Path, api: str, fields: str, container: str, reported: int) -> None:
    path = _write(
        tmp_path / "job.yaml",
        f"apiVersion: {api}\nkind: Job\nmetadata: {{name: app}}\nspec:\n  template:\n"
        f"    spec: {{{fields}, containers: [{{{container}}}]}}\n",
    )
    report = _checkov(path, code="CKV_K8S_23", resource="Job.default.app")
    assert len(security_tools.parse_checkov(json.dumps(report), root=tmp_path)) == reported


def _patch_scan(root: Path, path: Path, payload: JsonValue) -> ToolReport:
    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == root
        assert argv[argv.index("--framework") + 1] == "kubernetes"
        return ProcessOutput(1, json.dumps(payload), "")

    (result,) = _analyze(root, path, run, "checkov")
    return result


@pytest.mark.parametrize(
    "code",
    [
        "CKV_K8S_10",
        "CKV_K8S_12",
        "CKV_K8S_13",
        "CKV_K8S_20",
        "CKV_K8S_30",
        "CKV_K8S_31",
        "CKV_K8S_37",
        "CKV_K8S_43",
    ],
)
def test_filtered_container_patch_explains_checkov_exit_one(tmp_path: Path, code: str) -> None:
    path = _write(tmp_path / "update.yaml", _workload(container="name: worker\n          args: [start]"))
    report = _checkov(path, code=code, resource="Job.default.app")
    result = _patch_scan(tmp_path, path, report)
    assert result.completion is Completion.COMPLETE
    assert not result.diagnostics


def test_suppressed_check_does_not_turn_other_patch_warnings_into_protocol_errors(tmp_path: Path) -> None:
    patch = _workload(container="name: worker\n          securityContext: {privileged: true}")
    path = _write(tmp_path / "job.yaml", patch)
    report = _checkov(path, code="CKV_K8S_20", resource="Job.default.app")
    _mapping(report["results"])["skipped_checks"] = [{"check_id": "CKV_K8S_16"}]
    result = _patch_scan(tmp_path, path, report)
    assert result.completion is Completion.COMPLETE
    assert not result.diagnostics


def test_patch_keeps_explicit_violations_and_full_workload_warnings(tmp_path: Path) -> None:
    patch = _workload(container="name: worker\n          securityContext: {privileged: true}")
    path = _write(tmp_path / "mixed.yaml", patch + "---\n" + _workload().replace("name: app", "name: full"))
    reports: list[JsonValue] = [
        _checkov(path, code="CKV_K8S_20", resource="Job.default.app"),
        _checkov(path, code="CKV_K8S_16", resource="Job.default.app"),
        _checkov(path, code="CKV_K8S_20", resource="Job.default.full"),
    ]
    result = _patch_scan(tmp_path, path, reports)
    assert result.completion is Completion.COMPLETE
    assert [(d.code, d.severity) for d in result.diagnostics] == [
        ("CKV_K8S_16", Severity.ERROR),
        ("CKV_K8S_20", Severity.WARNING),
    ]


@pytest.mark.parametrize(
    "container",
    [
        "name: app\n          image: null",
        "args: [start]",
        "name: app\n          image: 1",
        "name: app\n          securityContext: {allowPrivilegeEscalation: true}",
        "name: app\n          securityContext: {seccompProfile: {type: Unconfined}}",
        "name: app\n          securityContext: {capabilities: {drop: []}}",
        "name: app\n          resources: {}",
        "name: app\n      initContainers: {}",
    ],
)
def test_only_inherited_container_settings_explain_checkov_exit_one(tmp_path: Path, container: str) -> None:
    path = _write(tmp_path / "job.yaml", _workload(container=container))
    report = _checkov(path, code="CKV_K8S_43", resource="Job.default.app")
    assert _patch_scan(tmp_path, path, report).completion is Completion.FAILED


@pytest.mark.parametrize(
    ("fragment", "replacement"),
    [
        ("spec:", "spec:\n  $patch: replace"),
        ("containers:", "$patch: replace\n      containers:"),
        ("name: worker", "name: worker\n          $patch: replace"),
        ("runAsNonRoot: true", "$patch: replace, runAsNonRoot: true"),
        ("runAsNonRoot: true", "$retainKeys: [runAsNonRoot], runAsNonRoot: true"),
    ],
)
def test_patch_directives_can_remove_inherited_settings(tmp_path: Path, fragment: str, replacement: str) -> None:
    patch = _workload(container="name: worker\n          securityContext: {runAsNonRoot: true}")
    path = _write(tmp_path / "job.yaml", patch.replace(fragment, replacement, 1))
    report = _checkov(path, code="CKV_K8S_20", resource="Job.default.app")
    assert _patch_scan(tmp_path, path, report).completion is Completion.FAILED


@pytest.mark.parametrize(("key", "value"), [("parsing_errors", 1), ("failed", 2), ("checkov_version", "unexpected")])
def test_filtered_patch_cannot_explain_incomplete_reports(tmp_path: Path, key: str, value: int | str) -> None:
    path = _write(tmp_path / "job.yaml", _workload(container="name: app"))
    report = _checkov(path, code="CKV_K8S_20", resource="Job.default.app")
    _mapping(report["summary"])[key] = value
    assert _patch_scan(tmp_path, path, report).completion is Completion.FAILED


@pytest.mark.parametrize("lines", [[0, 1], [1, 999]], ids=["before-start", "past-end"])
def test_filtered_patch_requires_valid_source_lines(tmp_path: Path, lines: list[int]) -> None:
    path = _write(tmp_path / "job.yaml", _workload(container="name: app"))
    report = _checkov(path, code="CKV_K8S_20", resource="Job.default.app")
    findings = _mapping(report["results"])["failed_checks"]
    assert is_object_list(findings)
    _mapping(findings[0])["file_line_range"] = lines
    assert _patch_scan(tmp_path, path, report).completion is Completion.FAILED


@pytest.mark.parametrize("code", ["CKV_K8S_20", "CKV_K8S_30", "CKV_K8S_37"])
def test_terraform_pod_hardening_findings_remain_advisory(tmp_path: Path, code: str) -> None:
    path = _write(tmp_path / "main.tf", 'resource "kubernetes_deployment_v1" "app" {}\n')
    report = _checkov(path, code=code, resource="kubernetes_deployment_v1.app")
    report["check_type"] = "terraform"
    (finding,) = security_tools.parse_checkov(json.dumps(report), root=tmp_path)
    assert finding.severity is Severity.WARNING


def test_a_privileged_merge_patch_is_still_an_error(tmp_path: Path) -> None:
    path = _write(tmp_path / "job.yml", _workload(container="name: app"))
    report = _checkov(path, code="CKV_K8S_16", resource="Job.default.app")
    assert security_tools.parse_checkov(json.dumps(report), root=tmp_path)[0].severity is Severity.ERROR


def test_mixed_static_and_template_images_do_not_hide_static_digest_findings(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "pod.yml",
        'apiVersion: v1\nkind: Pod\nmetadata:\n  name: app\nspec:\n  containers:\n    - image: "${IMAGE}"\n    - image: app:latest\n',
    )
    report = _checkov(path, code="CKV_K8S_43", resource="Pod.default.app")
    assert security_tools.parse_checkov(json.dumps(report), root=tmp_path)[0].severity is Severity.WARNING


@pytest.mark.parametrize("suffix", [".tf", ".tf.json"])
def test_terraform_kubernetes_digest_findings_never_use_yaml_template_classification(
    tmp_path: Path, suffix: str
) -> None:
    path = tmp_path / f"pod{suffix}"
    source = (
        'resource "kubernetes_deployment" "app" { image = "${var.image}" }\n'
        if suffix == ".tf"
        else '{"resource":{"kubernetes_deployment":{"app":{"image":"${var.image}"}}}}\n'
    )
    _write(path, source)
    report = _checkov(path, code="CKV_K8S_43", resource="kubernetes_deployment.app")
    report["check_type"] = "terraform"
    findings = security_tools.parse_checkov(json.dumps(report), root=tmp_path)
    assert len(findings) == 1
    assert findings[0].severity is Severity.WARNING
    assert findings[0].notes == ()


def test_security_routing_uses_actual_selected_source_and_offline_managed_config(tmp_path: Path) -> None:
    workflow = _write(tmp_path / ".github" / "workflows" / "ci.yml", "on: push\n")
    terraform = _write(tmp_path / "main.tf", "resource {}\n")
    config = _write(tmp_path / "settings.yml", "setting: true\n")
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        calls.append(tuple(argv))
        assert cwd == tmp_path
        assert "--offline" in argv
        assert "--no-config" in argv
        if "zizmor" in argv:
            assert "--strict-collection" in argv
            assert "--no-exit-codes" in argv
            assert "--no-ignores" in argv
            return ProcessOutput(0, json.dumps(_zizmor(workflow)), "")
        assert argv[argv.index("--framework") + 1] == "terraform"
        assert {
            "CKV_K8S_19",
            "CKV_K8S_23",
            "CKV_K8S_25",
            "CKV_K8S_26",
            "CKV_K8S_155",
            "CKV_K8S_156",
            "CKV_K8S_158",
        }.isdisjoint(argv[argv.index("--check") + 1].split(","))
        assert "--skip-download" in argv
        return ProcessOutput(1, json.dumps(_checkov(terraform)), "")

    reports = _analyze(tmp_path, tmp_path, run, "zizmor", "checkov")
    assert [report.name for report in reports] == ["zizmor", "checkov"]
    assert all(report.completion is Completion.COMPLETE for report in reports)
    assert [report.version for report in reports] == ["1.33.1", "3.4.16"]
    assert all(str(config) not in argv for argv in calls)


@pytest.mark.parametrize(("code", "payload"), [(0, "{}"), (1, "{}"), (2, "{}")])
def test_process_and_protocol_failures_are_execution_issues(tmp_path: Path, code: int, payload: str) -> None:
    path = _write(tmp_path / "main.tf", "resource {}\n")

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert "checkov" in argv
        assert cwd == tmp_path
        return ProcessOutput(code, payload, "")

    report = _analyze(tmp_path, path, run, "checkov")[0]
    assert report.completion is Completion.FAILED
    assert report.issues


def test_zizmor_exit_one_is_audit_failure_even_with_findings(tmp_path: Path) -> None:
    path = _write(tmp_path / "action.yml", "name: fixture\n")

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert "zizmor" in argv
        assert cwd == tmp_path
        return ProcessOutput(1, json.dumps(_zizmor(path)), "")

    report = _analyze(tmp_path, path, run, "zizmor")[0]
    assert report.completion is Completion.FAILED


@pytest.mark.parametrize("decorated", [False, True], ids=("bare", "recording"))
def test_security_process_preserves_environment_allowlist_and_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, decorated: bool
) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "synthetic")
    monkeypatch.setenv("GITHUB_TOKEN", "synthetic")
    monkeypatch.setenv("UV_INDEX_PASSWORD", "synthetic")
    safe_keys = ("UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR", "UV_TOOL_DIR")
    for key in safe_keys:
        monkeypatch.setenv(key, str(tmp_path / key))
    expected = ProcessOutput(37, "child output", "child diagnostic")

    def bounded(request: ProcessRequest) -> ProcessOutput:
        assert request.argv == ("checkov",)
        assert request.cwd == tmp_path
        assert "AWS_ACCESS_KEY_ID" not in request.environment
        assert "GITHUB_TOKEN" not in request.environment
        assert "UV_INDEX_PASSWORD" not in request.environment
        for key in safe_keys:
            assert request.environment[key] == str(tmp_path / key)
        assert request.timeout_seconds == 300
        return expected

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe the actual request after security policy and optional executor decoration.
        external, "_run_process", bounded
    )
    executor = (
        RequestExecutor(external.DEFAULT_EXECUTOR.run, external.DEFAULT_EXECUTOR.capabilities)
        if decorated
        else external.DEFAULT_EXECUTOR
    )
    assert (
        external._security_runner(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal _security_runner contract directly with controlled fixture data.
            executor, external.process_request(("checkov",), cwd=tmp_path), name="checkov"
        )
        == expected
    )


def test_upstream_selectors_and_exclusions_use_canonical_ids(tmp_path: Path) -> None:
    assert str(RuleSelector.parse("checkov:CKV_GCP_41")) == "checkov:CKV_GCP_41"
    assert manifest.validate_excluded_rule("checkov:CKV_GCP_41") == "checkov:CKV_GCP_41"
    assert manifest.validate_excluded_rule("zizmor:template-injection") == "zizmor:template-injection"
    standards = Standards(tmp_path)
    valid = standards.analyze([], rules=["checkov:CKV_GCP_41", "zizmor:template-injection"])
    assert valid.completion is Completion.COMPLETE
    invalid = standards.analyze([], rules=["checkov:CKV_GCP_999"])
    assert invalid.completion is Completion.FAILED
    assert any(
        "unknown or invalid rule selector" in issue.message for report in invalid.tools for issue in report.issues
    )
    with pytest.raises(ValueError, match="unknown Standards rule exclusion"):
        manifest.validate_excluded_rule("checkov:CKV_GCP_999")


@pytest.mark.parametrize("tool", security_tools.TOOLS)
def test_public_analysis_retains_only_the_selected_upstream_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    if tool == "checkov":
        path = _write(tmp_path / "main.tf", 'resource "google_project_iam_member" "app" {}\n')
        payload = _checkov(path)
        results = _mapping(payload["results"])
        findings = results["failed_checks"]
        assert is_object_list(findings)
        findings.append({**_mapping(findings[0]), "check_id": "CKV_GCP_95"})
        _mapping(payload["summary"])["failed"] = 2
        rule = "CKV_GCP_41"
    else:
        path = _write(tmp_path / ".github" / "workflows" / "ci.yml", "on: push\n")
        payload = _zizmor(path)
        runs = payload["runs"]
        assert isinstance(runs, list)
        findings = _mapping(runs[0])["results"]
        assert is_object_list(findings)
        findings.append({**_mapping(findings[0]), "ruleId": "zizmor/dangerous-triggers"})
        rule = "template-injection"
    binary_directory = tmp_path / "bin"
    binary_directory.mkdir()
    executable = binary_directory / "uvx"
    expected = ["--check", rule] if tool == "checkov" else ["--persona", "auditor"]
    _write(
        executable,
        "#!/usr/bin/env python3\nimport sys\n"
        f"expected = {expected!r}\n"
        "assert sys.argv[sys.argv.index(expected[0]) + 1] == expected[1]\n"
        f"print({json.dumps(payload)!r})\n",
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(binary_directory), prepend=":")
    report = Standards(tmp_path).analyze([str(path)], external=True, rules=[f"{tool}:{rule}"])
    assert report.completion is Completion.COMPLETE
    assert [item.code for item in report.diagnostics] == [rule]
    assert [item.source for item in report.diagnostics] == [tool]


def test_security_adoption_detects_sources_and_prepares_tools_separately(tmp_path: Path) -> None:
    _write(tmp_path / "action.yml", "name: fixture\n")
    _write(tmp_path / "main.tf", "resource {}\n")
    detected = scaffold.detect(tmp_path)
    assert detected.actions
    assert detected.infrastructure
    selected = manifest.default_configs(
        has_python=False, has_typescript=False, has_actions=detected.actions, has_infrastructure=detected.infrastructure
    )
    assert {"zizmor", "checkov"}.issubset(selected)
    commands = lifecycle.install_commands(tmp_path, detected, hook_manager="none")
    assert len(commands) == 4
    assert sum("zizmor" in command.argv for command in commands) == 1
    assert all("--offline" not in command.argv for command in commands)
    disabled = scaffold.configured_ecosystems(detected, ())
    disabled_commands = lifecycle.install_commands(tmp_path, disabled, hook_manager="none")
    assert not any(name in command.argv for command in disabled_commands for name in security_tools.TOOLS)


@pytest.mark.parametrize("tool", security_tools.TOOLS)
@pytest.mark.parametrize("state", ["current", "missing", "drift"])
def test_doctor_recognizes_and_verifies_adopted_security_configs(tmp_path: Path, tool: str, state: str) -> None:
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=(tool,),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
    )
    _write(tmp_path / manifest.MANIFEST_NAME, adopted.render())
    source, target = configs.CONFIG_NAMES[tool]
    if state == "current":
        (tmp_path / target).write_bytes((CONFIGS_DIR / source).read_bytes())
    elif state == "drift":
        _write(tmp_path / target, "different: true\n")
    findings = doctor.diagnose_adoption_health(tmp_path)
    assert not any(finding.id == "doctor.config.unknown" for finding in findings)
    assert any(finding.id == f"doctor.config.{state}" and finding.where == target for finding in findings)


def test_ci_prepares_pinned_tools_before_offline_analysis(tmp_path: Path) -> None:
    ecosystems = scaffold.Ecosystems(python=False, typescript=False, actions=True, infrastructure=True)
    workflow = scaffold.github_ci_workflow(tmp_path, ecosystems=ecosystems)
    for tool in security_tools.TOOLS:
        assert f"--from {tool}=={security_tools.VERSIONS[tool]} {tool} --version" in workflow
        assert workflow.index(f"Prepare pinned {tool}") < workflow.index("Run standards")


def test_old_manifest_does_not_implicitly_enable_new_security_capabilities(tmp_path: Path) -> None:
    _write(tmp_path / manifest.MANIFEST_NAME, 'schema = 4\nbundle = "8.12.1"\n[capabilities]\ndisable = []\n')
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert "zizmor" not in adopted.enabled_capabilities
    assert "checkov" not in adopted.enabled_capabilities


def test_terraform_json_is_routed_to_checkov(tmp_path: Path) -> None:
    path = _write(tmp_path / "main.tf.json", '{"resource":{}}\n')

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert str(path) in argv
        assert cwd == tmp_path
        return ProcessOutput(1, json.dumps(_checkov(path)), "")

    reports = _analyze(tmp_path, path, run, "checkov")
    assert len(reports) == 1
    assert reports[0].completion is Completion.COMPLETE


@pytest.mark.parametrize(
    "source",
    [
        "  apiVersion: v1\n  kind: Pod\n  metadata: {name: app}\n",
        '"apiVersion": v1\n"kind": Pod\nmetadata: {name: app}\n',
        "apiVersion: v1\nkind: List\nitems:\n  - apiVersion: v1\n    kind: Pod\n    metadata: {name: app}\n",
    ],
)
def test_kubernetes_discovery_parses_valid_yaml_ownership(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "manifest.yml", source)
    assert security_tools.select_inputs([str(path)], root=tmp_path).kubernetes == (str(path),)


def test_nested_metadata_does_not_own_generic_yaml(tmp_path: Path) -> None:
    path = _write(tmp_path / "dataset.yml", "fields:\n  apiVersion: text\n  kind: text\n")
    assert security_tools.select_inputs([str(path)], root=tmp_path).kubernetes == ()


@pytest.mark.parametrize(
    "source",
    [
        "{apiVersion: v1, kind: Pod, metadata: {name: app}}\n",
        '{"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "app"}}\n',
        "{apiVersion: v1,\n kind: Pod, metadata: {name: app}}\n",
    ],
)
def test_kubernetes_discovery_does_not_depend_on_block_key_spelling(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "manifest.yml", source)
    assert security_tools.select_inputs([str(path)], root=tmp_path).kubernetes == (str(path),)


@pytest.mark.parametrize(
    "source",
    [
        "fields: {apiVersion: text, kind: text}\n",
        'description: \'{"apiVersion": "v1", "kind": "Pod"}\'\n',
        "description: |\n  {apiVersion: v1, kind: Pod}\n",
    ],
)
def test_nested_or_quoted_flow_keys_do_not_own_generic_yaml(tmp_path: Path, source: str) -> None:
    path = _write(tmp_path / "dataset.yml", source)
    assert security_tools.select_inputs([str(path)], root=tmp_path).kubernetes == ()


def test_discovery_ignores_large_unrelated_dataset_but_limits_owned_sources(tmp_path: Path) -> None:
    dataset = _write(tmp_path / "dataset.yml", "rows:\n" + "  - value\n" * 250_000)
    assert not scaffold.detect(tmp_path).infrastructure
    # Explicit adoption of an unrelated capability must also complete discovery.
    assert plan_init(tmp_path, configs=("yamllint",), hook_manager="none").scaffold.configs == ("yamllint",)
    _write(dataset, "apiVersion: v1\nkind: Pod\n" + "# padding\n" * 250_000)
    with pytest.raises(ValueError, match="2 MiB size limit"):
        security_tools.select_inputs([str(dataset)], root=tmp_path)


@pytest.mark.parametrize(
    "capabilities", [frozenset({"zizmor"}), frozenset({"checkov"})], ids=["zizmor-only", "gcp-only"]
)
def test_unrelated_security_selection_does_not_read_kubernetes_yaml(
    tmp_path: Path, capabilities: frozenset[str]
) -> None:
    path = tmp_path / "pod.yml"
    path.write_bytes(b"apiVersion: v1\nkind: Pod\n\xff")
    inputs = security_tools.select_inputs(
        [str(path)], root=tmp_path, capabilities=capabilities, checkov_rule_ids=frozenset({"CKV_GCP_95"})
    )
    assert inputs.kubernetes == ()


@pytest.mark.parametrize(
    ("kind", "prefix", "container_key", "companion", "severity"),
    [
        ("Pod", "spec:\n", "containers", "app@sha256:abc", Severity.INFO),
        ("PodTemplate", "template:\n  spec:\n", "containers", "app@sha256:abc", Severity.INFO),
        ("Deployment", "spec:\n  template:\n    spec:\n", "containers", "app@sha256:abc", Severity.INFO),
        (
            "CronJob",
            "spec:\n  jobTemplate:\n    spec:\n      template:\n        spec:\n",
            "containers",
            "app@sha256:abc",
            Severity.INFO,
        ),
        ("Pod", "spec:\n", "initContainers", "app:latest", Severity.WARNING),
    ],
)
def test_digest_deferral_uses_only_upstream_container_paths(
    tmp_path: Path, *, kind: str, prefix: str, container_key: str, companion: str, severity: Severity
) -> None:
    path = tmp_path / "pod.yml"
    indentation = " " * (len(prefix.splitlines()[-1]) - len(prefix.splitlines()[-1].lstrip()) + 2)
    source = (
        f"apiVersion: v1\nkind: {kind}\nmetadata:\n  name: app\n  annotations:\n    image: logo.svg\n{prefix}"
        f'{indentation}containers:\n{indentation}  - image: "${{IMAGE}}"\n'
    )
    if container_key != "containers":
        source += f"{indentation}{container_key}:\n"
    source += f"{indentation}  - image: {companion}\n"
    _write(path, source)
    report = _checkov(path, code="CKV_K8S_43", resource=f"{kind}.default.app")
    assert security_tools.parse_checkov(json.dumps(report), root=tmp_path)[0].severity is severity


def test_list_digest_deferral_is_scoped_to_the_upstream_resource(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "pods.yml",
        "apiVersion: v1\nkind: List\nitems:\n  - apiVersion: v1\n    kind: Pod\n"
        '    metadata: {name: app}\n    spec:\n      containers:\n        - image: "${IMAGE}"\n'
        "  - apiVersion: v1\n    kind: Pod\n    metadata: {name: other}\n"
        "    spec:\n      containers:\n        - image: app:latest\n",
    )
    for resource, severity in (("Pod.default.app", Severity.INFO), ("Pod.default.other", Severity.WARNING)):
        report = _checkov(path, code="CKV_K8S_43", resource=resource)
        assert security_tools.parse_checkov(json.dumps(report), root=tmp_path)[0].severity is severity


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize("payload", ["valid", "broken"])
def test_explicit_zizmor_audit_enables_auditor_persona_without_relaxing_protocol(
    tmp_path: Path, selected: bool, payload: str
) -> None:
    path = _write(tmp_path / "action.yml", "name: fixture\n")

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        assert ("--persona" in argv) is selected
        if selected:
            assert argv[argv.index("--persona") + 1] == "auditor"
        return ProcessOutput(0, json.dumps(_zizmor(path)) if payload == "valid" else "{}", "")

    report = analyze_external(
        [str(path)],
        root=tmp_path,
        trust=TrustMode.SAFE,
        runner=FakeProcessExecutor(run),
        capabilities=frozenset({"zizmor"}),
        security_selection=RuleSelection(frozenset({RuleSelector.parse("zizmor:concurrency-limits")}))
        if selected
        else None,
    )[0]
    assert report.completion is (Completion.COMPLETE if payload == "valid" else Completion.FAILED)


@pytest.mark.parametrize("audit", sorted(security_tools.ZIZMOR_ONLINE_ONLY))
def test_online_only_zizmor_selectors_fail_with_offline_diagnostic(tmp_path: Path, audit: str) -> None:
    selector = f"zizmor:{audit}"
    assert manifest.validate_excluded_rule(selector) == selector
    report = Standards(tmp_path).analyze([], rules=[selector])
    assert report.completion is Completion.FAILED
    assert any("cannot run in offline analysis" in issue.message for tool in report.tools for issue in tool.issues)


@pytest.mark.parametrize("code", ["CKV_GCP_95", "CKV_K8S_43"])
def test_explicit_checkov_selection_limits_checks_and_preserves_terraform_provider_coverage(
    tmp_path: Path, code: str
) -> None:
    terraform = _write(tmp_path / "main.tf", 'locals { region = "local" }\n')
    pod = _write(tmp_path / "pod.yml", "apiVersion: v1\nkind: Pod\nspec:\n  containers: [\n")
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        calls.append(tuple(argv))
        assert argv[argv.index("--check") + 1] == code
        assert argv[argv.index("--framework") + 1] == "terraform"
        return ProcessOutput(0, json.dumps(_empty_checkov_summary()), "")

    paths = [str(terraform), str(pod)] if code == "CKV_GCP_95" else [str(terraform)]
    reports = analyze_external(
        paths,
        root=tmp_path,
        trust=TrustMode.SAFE,
        runner=FakeProcessExecutor(run),
        capabilities=frozenset({"checkov"}),
        security_selection=RuleSelection(frozenset({RuleSelector.parse(f"checkov:{code}")})),
    )
    assert len(calls) == 1
    assert all(str(pod) not in argv for argv in calls)
    assert len(reports) == 1
    assert reports[0].completion is Completion.COMPLETE


@pytest.mark.parametrize("filename", [".github/workflows/ci.yml", "actions/check/action.yaml"])
def test_zizmor_uses_one_canonical_invocation_for_workflows_and_composite_actions(
    tmp_path: Path, filename: str
) -> None:
    path = _write(tmp_path / filename, "name: fixture\n")
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], *, cwd: Path) -> ProcessOutput:
        assert cwd == tmp_path
        calls.append(tuple(argv))
        assert tuple(argv[:3]) == ("uvx", "--no-config", "--isolated")
        assert "--collect=all" in argv
        assert "--strict-collection" in argv
        assert "--format=sarif" in argv
        assert argv[-1] == str(path)
        return ProcessOutput(0, json.dumps(_zizmor(path)), "")

    reports = _analyze(tmp_path, path, run, "zizmor")
    assert len(calls) == 1
    assert len(reports) == 1
    assert reports[0].name == "zizmor"
    assert reports[0].completion is Completion.COMPLETE
    assert len(reports[0].diagnostics) == 1


@pytest.mark.parametrize("secondary", ["valid", "remote", "outside-source"])
def test_zizmor_grouped_locations_preserve_one_finding_and_validate_every_primary(
    tmp_path: Path, secondary: str
) -> None:
    path = _write(tmp_path / "action.yml", "name: fixture\n")
    payload = _zizmor(path)
    runs = payload["runs"]
    assert isinstance(runs, list)
    findings = _mapping(runs[0])["results"]
    assert is_object_list(findings)
    locations = _mapping(findings[0])["locations"]
    assert is_object_list(locations)
    uri = "https://example.invalid/action.yml" if secondary == "remote" else path.as_uri()
    locations.append(
        {
            "physicalLocation": {
                "artifactLocation": {"uri": uri},
                "region": {"startLine": 99 if secondary == "outside-source" else 1, "startColumn": 1},
            }
        }
    )
    if secondary == "valid":
        assert len(security_tools.parse_zizmor(json.dumps(payload), root=tmp_path)) == 1
    else:
        with pytest.raises(ValueError, match=r"nonlocal artifact|position outside readable source"):
            security_tools.parse_zizmor(json.dumps(payload), root=tmp_path)
