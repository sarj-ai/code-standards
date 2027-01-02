from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.require_liveness_probe_timeout import RequireLivenessProbeTimeout


_RULE = RequireLivenessProbeTimeout()
_PATH = Path("main.tf")
_HTTP = "http_get {\n      port = 8080\n    }"


def _resource(probe: str, kind: str = "kubernetes_deployment_v1", lifecycle: str = "") -> str:
    return (
        f'resource "{kind}" "api" {{\n'
        "  spec {\n  template {\n  spec {\n  container {\n"
        f'    name = "api"\n    {probe}\n'
        f"  }}\n  }}\n  }}\n  }}\n  {lifecycle}\n}}\n"
    )


def _liveness(handler: str = _HTTP, timing: str = "") -> str:
    return f"liveness_probe {{\n    {handler}\n    period_seconds = 10\n    {timing}\n    }}"


def test_documented_examples() -> None:
    verify_native_rule(RequireLivenessProbeTimeout, analyze)


def test_warns_at_the_probe(subtests: pytest.Subtests) -> None:
    for name, source in [
        ("http", _resource(_liveness())),
        ("grpc", _resource(_liveness("grpc {\n port = 50051\n }"))),
        ("command", _resource(_liveness('exec {\n command = ["redis-cli", "ping"]\n }'))),
        ("literal-null", _resource(_liveness(timing="timeout_seconds = null"))),
        ("only-in-a-comment", _resource(_liveness(timing="# timeout_seconds = 5"))),
        ("stateful-set", _resource(_liveness(), "kubernetes_stateful_set_v1")),
        ("cloud-run", _resource(_liveness(), "google_cloud_run_v2_service")),
        ("other-ignored-change", _resource(_liveness(), lifecycle="lifecycle {\n ignore_changes = [metadata]\n }")),
    ]:
        with subtests.test(name=name):
            [finding] = _RULE.check(_PATH, source)
            assert (finding.line, finding.code, finding.severity) == (7, "SARJ298", DefaultLevel.WARNING)
            assert ".api sets no timeout_seconds" in finding.message


def test_warns_for_each_probe() -> None:
    source = _resource(
        f"{_liveness()}\n  }}\n  container {{\n    {_liveness(timing='timeout_seconds = 5')}\n  }}\n  container {{\n    {_liveness()}"
    )
    assert len(_RULE.check(_PATH, source)) == 2


def test_reads_dynamic_blocks() -> None:
    probe = f'dynamic "liveness_probe" {{\n    for_each = var.probes\n    content {{\n    {_HTTP}\n    TIMEOUT\n    }}\n    }}'
    assert len(_RULE.check(_PATH, _resource(probe.replace("TIMEOUT", "")))) == 1
    assert _RULE.check(_PATH, _resource(probe.replace("TIMEOUT", "timeout_seconds = 5"))) == []


def test_accepts(subtests: pytest.Subtests) -> None:
    for name, source in [
        ("five-seconds", _resource(_liveness(timing="timeout_seconds = 5"))),
        ("one-second-on-purpose", _resource(_liveness(timing="timeout_seconds = 1"))),
        ("expression", _resource(_liveness(timing="timeout_seconds = var.timeout"))),
        ("port", _resource(_liveness("tcp_socket {\n port = 8080\n }"))),
        ("no-handler", _resource(_liveness("period_seconds = 5"))),
        ("readiness", _resource(_liveness().replace("liveness", "readiness"))),
        ("startup", _resource(_liveness().replace("liveness", "startup"))),
        ("another-provider", _resource(_liveness(), "nomad_job")),
        ("data-source", _resource(_liveness()).replace("resource", "data")),
        ("ignores-all-changes", _resource(_liveness(), lifecycle="lifecycle {\n ignore_changes = all\n }")),
        ("invalid-source", _resource(_liveness())[:-2]),
    ]:
        with subtests.test(name=name):
            assert _RULE.check(_PATH, source) == []


def test_follows_ignored_changes(subtests: pytest.Subtests) -> None:
    container = "spec[0].template[0].spec[0].container[0]"
    for setting, warnings in [
        ("spec", 0),
        ("spec[0].template", 0),
        (f"{container}.liveness_probe", 0),
        (f"{container}.liveness_probe[0].timeout_seconds", 0),
        (f"{container}.image", 1),
        (f"{container}.liveness_probe[0].period_seconds", 1),
    ]:
        with subtests.test(setting=setting):
            source = _resource(_liveness(), lifecycle=f"lifecycle {{\n ignore_changes = [{setting}]\n }}")
            assert len(_RULE.check(_PATH, source)) == warnings


def test_skips_modules_with_overrides(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(_resource(_liveness()))
    assert len(analyze([_RULE.id], [main])) == 1
    (tmp_path / "site_override.tf").write_text(_resource(_liveness(timing="timeout_seconds = 5")))
    assert analyze([_RULE.id], [main]) == []
