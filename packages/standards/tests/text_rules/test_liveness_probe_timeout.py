from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.text_rules.liveness_probe_timeout import LivenessProbeTimeout
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


_PATH = Path("deploy/api.yaml")
_HTTP = "httpGet: { path: /health, port: 8080 }"
_LINE = 10


def _manifest(probe: str, *, kind: str = "Deployment", image: str = "image: example/api") -> str:
    return (
        f"apiVersion: apps/v1\nkind: {kind}\nmetadata: {{ name: api }}\nspec:\n  template:\n    spec:\n      containers:\n"
        f"        - name: api\n          livenessProbe:\n            {probe}\n            periodSeconds: 10\n          {image}\n"
    )


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [finding.line for finding in LivenessProbeTimeout().check(path, source)]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:liveness-probe-timeout"))
    assert rule.spec.default_level is DefaultLevel.WARNING
    verify_examples(rule.spec.examples, rule.analyze)


def test_text_checker_reads_every_yaml_file(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for name in ("api.yaml", "k8s/base/api.yml"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_manifest(_HTTP))
        with subtests.test(name=name):
            findings = textlint.check_paths([str(path)], root=tmp_path, rule_ids=frozenset({LivenessProbeTimeout.id}))
            assert [(finding.line, finding.code) for finding in findings] == [(_LINE, "SARJ365")]


def test_warns_at_the_probe(subtests: pytest.Subtests) -> None:
    for name, source in [
        ("http", _manifest(_HTTP)),
        ("grpc", _manifest("grpc: { port: 50051 }")),
        ("command", _manifest("exec: { command: [redis-cli, ping] }")),
        ("null", _manifest(f"{_HTTP}\n            timeoutSeconds: null")),
        ("port-removed", _manifest(f"{_HTTP}\n            tcpSocket: null")),
        ("stateful-set", _manifest(_HTTP, kind="StatefulSet")),
    ]:
        with subtests.test(name=name):
            assert _lines(source) == [_LINE]


def test_warns_in_every_document_and_item() -> None:
    source = f"{_manifest(_HTTP)}---\n{_manifest('tcpSocket: { port: 8080 }')}---\n{_manifest(_HTTP)}"
    assert _lines(source) == [_LINE, _LINE + 2 * 13]


def test_warns_at_each_use_of_a_shared_probe() -> None:
    shared = (
        f"first: {{ image: a, livenessProbe: &probe {{ {_HTTP} }} }}\nsecond: {{ image: b, livenessProbe: *probe }}\n"
    )
    assert _lines(shared) == [1, 2]


def test_accepts(subtests: pytest.Subtests) -> None:
    for name, source in [
        ("five-seconds", _manifest(f"{_HTTP}\n            timeoutSeconds: 5")),
        ("one-second-on-purpose", _manifest(f"{_HTTP}\n            timeoutSeconds: 1")),
        ("port", _manifest("tcpSocket: { port: 8080 }")),
        ("patch-to-a-port", _manifest("httpGet: null\n            tcpSocket: { port: http }")),
        ("helm-values", _manifest("path: /health")),
        ("patch-without-an-image", _manifest(_HTTP, image="ports: []")),
        ("readiness", _manifest(_HTTP).replace("liveness", "readiness")),
        ("startup", _manifest(_HTTP).replace("liveness", "startup")),
        ("helm-template", _manifest(f"{{{{- toYaml .probe }}}}\n            {_HTTP}")),
        ("duplicate-key", _manifest(_HTTP).replace("          image", "          livenessProbe: {}\n          image")),
    ]:
        with subtests.test(name=name):
            assert _lines(source) == []


def test_reads_merged_values() -> None:
    merged = _manifest(f"<<: *defaults\n            {_HTTP}")
    assert _lines(f"x-defaults: &defaults {{ timeoutSeconds: 5 }}\n{merged}") == []
    assert _lines(f"x-defaults: &defaults {{ failureThreshold: 5 }}\n{merged}") == [_LINE + 1]


def test_accepts_helm_values_with_an_image_object() -> None:
    assert _lines(f"image:\n  tag: v2\nlivenessProbe:\n  {_HTTP}\n") == []


def test_ignores_other_files() -> None:
    assert _lines(_manifest(_HTTP), Path("README.md")) == []
