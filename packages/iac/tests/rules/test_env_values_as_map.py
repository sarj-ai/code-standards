from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.autofix import fix_source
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


def _fix(source: str) -> str:
    return fix_source(Path("main.tf"), source, rule_ids=[EnvValuesAsMap.id])


def test_documented_examples() -> None:
    verify_native_rule(EnvValuesAsMap, analyze)


@pytest.mark.parametrize(
    "source",
    [
        _resource("".join(map(_env, _NAMES[:4])) + _SECRET),
        _resource("".join(map(_env, _NAMES)), kind="kubernetes_deployment_v1"),
        _resource("".join(map(_env, _NAMES[:3]))) + _resource("".join(map(_env, _NAMES[:3]))),
        _resource("".join(_env("${var.prefix}_" + name) for name in _NAMES)),
    ],
    ids=["four-plain-and-a-secret", "kubernetes-list", "two-short-containers", "computed-names"],
)
def test_other_env_blocks_are_not_reported(source: str) -> None:
    assert _lines(source) == []


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_fix_keeps_the_rest_of_the_container(newline: str) -> None:
    source = _resource(_SECRET + "\n" + "\n".join(map(_env, _NAMES)) + "\n" + _SECRET).replace("\n", newline)

    fixed = _fix(source)

    assert fixed == _resource(
        _SECRET
        + '\n      dynamic "env" {\n        for_each = {\n'
        + "".join(f"          {name:<7} = var.x\n" for name in _NAMES)
        + "        }\n        content {\n          name  = env.key\n          value = env.value\n        }\n      }\n\n"
        + _SECRET
    ).replace("\n", newline)
    assert _lines(fixed) == []


@pytest.mark.parametrize(
    "body",
    [
        "".join(map(_env, (*_NAMES, "ALPHA"))),
        "".join(map(_env, _NAMES[:3])) + "      # Limits\n" + "".join(map(_env, _NAMES[3:])),
        "".join(map(_env, _NAMES[:3])) + _SECRET + "".join(map(_env, _NAMES[3:])),
        "".join(map(_env, _NAMES[:4])) + _env("ECHO", "var.x # why"),
        "".join(map(_env, _NAMES[:4])) + _env("ECHO", 'join(",", [\n          "a",\n        ])'),
        "".join(map(_env, _NAMES[:4])) + _env("app.name"),
    ],
    ids=["repeated-name", "comment-between", "secret-between", "comment-after-value", "value-on-lines", "dotted-name"],
)
def test_fix_leaves_blocks_it_cannot_move(body: str) -> None:
    source = _resource(body)

    assert _lines(source) == [4]
    assert _fix(source) == source
