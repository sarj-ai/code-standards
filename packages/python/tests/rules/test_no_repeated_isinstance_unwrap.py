from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_repeated_isinstance_unwrap import NoRepeatedIsinstanceUnwrap


_RULE = "no-repeated-isinstance-unwrap"
_IMPORTS = """\
from sdk.models import Call as ClientCall
from sdk.types import UNSET, Unset
"""
_CHECKS = """\
def describe(call: "ClientCall"):
    return Evidence(
        call.status if isinstance(call.status, str) else None,
        call.number if isinstance(call.number, int) else None,
        call.cause if isinstance(call.cause, str) else None,
    )

async def observe(call: ClientCall):
    return Evidence(
        call.status if isinstance(call.status, str) else None,
        call.number if isinstance(call.number, int) else None,
    )
"""


def test_documented_examples() -> None:
    verify_native_rule(NoRepeatedIsinstanceUnwrap, analyze)


def test_reports_once_per_function_at_the_first_nested_unwrap(tmp_path: Path) -> None:
    path = tmp_path / "consumer.py"
    path.write_text(_IMPORTS + _CHECKS, encoding="utf-8")

    findings = analyze([_RULE], [path])

    assert [(finding.line, finding.severity) for finding in findings] == [(5, Severity.WARNING), (12, Severity.WARNING)]


@pytest.mark.parametrize(
    ("imports", "checks"),
    [
        pytest.param(
            _IMPORTS.replace("sdk.types", "another_sdk.types"),
            _CHECKS,
            id="unrelated-sentinel-import",
        ),
        pytest.param(_IMPORTS, _CHECKS.replace("ClientCall", "DomainCall"), id="first-party-receivers"),
        pytest.param(
            _IMPORTS,
            _CHECKS.replace("call.cause if isinstance(call.cause, str) else None", "call.cause"),
            id="four-unwraps",
        ),
        pytest.param(
            _IMPORTS,
            _CHECKS.replace("call.cause if isinstance(call.cause, str) else None", "call.cause")
            + "def status(call: ClientCall):\n    return call.status if isinstance(call.status, str) else None\n",
            id="statement-owned-by-type-dispatch",
        ),
        pytest.param(
            _IMPORTS,
            _CHECKS.replace("call.cause if isinstance(call.cause, str) else None", "call.cause")
            + "def default(evidence=Evidence(cache.status if isinstance(cache.status, str) else None)):\n"
            "    return evidence\n",
            id="default-expression-outside-function-body",
        ),
        pytest.param(
            _IMPORTS,
            _CHECKS.replace(
                "call.cause if isinstance(call.cause, str) else None",
                "call.number if isinstance(call.cause, str) else None",
            ),
            id="different-tested-and-returned-attributes",
        ),
        pytest.param(
            _IMPORTS,
            _CHECKS.replace("\n    )\n\nasync def observe(call: ClientCall):\n    return Evidence(", ""),
            id="one-boundary-function",
        ),
        pytest.param(_IMPORTS + "from checks import isinstance\n", _CHECKS, id="shadowed-builtin"),
    ],
)
def test_leaves_unproven_or_isolated_unwraps_clean(tmp_path: Path, imports: str, checks: str) -> None:
    path = tmp_path / "consumer.py"
    path.write_text(imports + checks, encoding="utf-8")

    assert analyze([_RULE], [path]) == []
