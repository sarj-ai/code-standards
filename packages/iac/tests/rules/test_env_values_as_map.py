from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.env_values_as_map import EnvValuesAsMap


_NAMES = ("ALPHA", "BRAVO", "CHARLIE", "DELTA", "ECHO")
_SECRET = (
    '      env {\n        name = "KEY"\n        value_source {\n          secret_key_ref {\n            secret = "key"\n'
    "          }\n        }\n      }\n"
)


def _env(name: str, value: str = "var.x") -> str:
    return f'      env {{\n        name  = "{name}"\n        value = {value}\n      }}\n'


def _resource(body: str, kind: str = "google_cloud_run_v2_job") -> str:
    return f'resource "{kind}" "api" {{\n  template {{\n    containers {{\n{body}    }}\n  }}\n}}\n'


def _lines(source: str) -> list[int]:
    return [diagnostic.line for diagnostic in EnvValuesAsMap().check(Path("main.tf"), source)]


def test_documented_examples() -> None:
    verify_native_rule(EnvValuesAsMap, analyze)


@pytest.mark.parametrize(
    "source",
    [
        _resource("".join(map(_env, _NAMES[:4])) + _SECRET),
        _resource("".join(map(_env, _NAMES)), kind="kubernetes_deployment_v1"),
        _resource("".join(map(_env, _NAMES[:3]))) + _resource("".join(map(_env, _NAMES[:3]))),
        _resource("".join(_env("${var.prefix}_" + name) for name in _NAMES)),
        _resource(_SECRET * 5),
    ],
    ids=["four-plain-and-a-secret", "kubernetes-list", "two-short-containers", "computed-names", "five-secrets"],
)
def test_other_env_blocks_are_not_reported(source: str) -> None:
    assert _lines(source) == []


def test_containers_are_counted_apart_and_reported_at_their_first_block() -> None:
    source = _resource(_SECRET + "".join(map(_env, _NAMES))) + _resource("".join(map(_env, _NAMES)))

    assert _lines(source) == [12, 38]


@pytest.mark.parametrize(
    "kind", ["google_cloud_run_service", "google_cloud_run_v2_service", "google_cloud_run_v2_worker_pool"]
)
def test_every_cloud_run_resource_is_read(kind: str) -> None:
    assert _lines(_resource("".join(map(_env, _NAMES)), kind=kind)) == [4]


def _flag(name: str) -> str:
    return f'    database_flags {{\n      name  = "{name}"\n      value = "on"\n    }}\n'


@pytest.mark.parametrize(
    ("kind", "flags", "expected"),
    [
        ("google_sql_database_instance", "".join(map(_flag, _NAMES)), [3]),
        ("google_sql_database_instance", "".join(map(_flag, _NAMES[:4])), []),
        ("google_sql_database_instance", "".join(_flag("${var.prefix}_" + name) for name in _NAMES), []),
        ("google_alloydb_instance", "".join(map(_flag, _NAMES)), []),
    ],
    ids=["five", "four", "computed-names", "another-resource"],
)
def test_database_flags(kind: str, flags: str, expected: list[int]) -> None:
    assert _lines(f'resource "{kind}" "main" {{\n  settings {{\n{flags}  }}\n}}\n') == expected
