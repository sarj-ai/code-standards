from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_result_over_caught_builtin_error import PreferResultOverCaughtBuiltinError


def test_documented_examples() -> None:
    verify_native_rule(PreferResultOverCaughtBuiltinError, analyze)


def test_imported_callee_counts_distinct_rejections(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "outcome-fixture"\nversion = "0.1.0"\n')
    producer = tmp_path / "producer.py"
    producer.write_text(
        """def prepare(ref: str, allowed: bool) -> str:
    if not ref:
        message = "missing ref"
        raise ValueError(message)
    if not allowed:
        message = f"ref {ref} is outside the workspace"
        raise ValueError(message)
    return ref
"""
    )
    caller = tmp_path / "caller.py"
    caller.write_text(
        """import producer as service

def main(ref: str) -> int:
    try:
        print(service.prepare(ref, ref.startswith("refs/")))
    except (ValueError, PermissionError):
        return 2
    return 0
"""
    )
    (finding,) = analyze([PreferResultOverCaughtBuiltinError.id], [producer, caller])
    assert finding.path == producer
    assert finding.severity is Severity.ERROR
    assert "2 distinct rejections" in finding.message


def test_receiver_and_permission_handler() -> None:
    source = """class Operation:
    def select(self, allowed: bool) -> str:
        if not allowed:
            raise PermissionError("permission omitted")
        return "selected"

    def launch(self, allowed: bool) -> str:
        try:
            return self.select(allowed)
        except PermissionError:
            return "denied"
"""
    (finding,) = PreferResultOverCaughtBuiltinError().check(Path("app/operation.py"), source)
    assert "PermissionError" in finding.message
    assert finding.fixes == ()


_PRODUCER = """def prepare(value: str) -> str:
    if not value:
        raise ValueError("missing value")
    return value
"""


@pytest.mark.parametrize(
    "consumer",
    [
        """def main(value: str) -> str:
    try:
        return prepare(value)
    except Exception:
        return "fallback"
""",
        """def main(value: str) -> str:
    try:
        return prepare(value)
    except ValueError:
        raise
""",
        """def main(prepare, value: str) -> str:
    try:
        return prepare(value)
    except ValueError:
        return "fallback"
""",
        """def main(value: str) -> str:
    try:
        print(value)
    except ValueError:
        return prepare(value)
    else:
        return prepare(value)
""",
        """def main(value: str):
    try:
        def deferred() -> str:
            return prepare(value)
        return deferred
    except ValueError:
        return None
""",
        """from pydantic import AfterValidator
from typing import Annotated

def check(value: str) -> str:
    return prepare(value)

type Value = Annotated[str, AfterValidator(check)]

def main(value: str) -> str:
    try:
        return prepare(value)
    except ValueError:
        return "fallback"
""",
    ],
    ids=["broad-handler", "reraise", "shadowed-call", "unprotected-call", "deferred-call", "validator-callee"],
)
def test_requires_resolved_recovery_consumer(consumer: str) -> None:
    assert PreferResultOverCaughtBuiltinError().check(Path("app/operation.py"), _PRODUCER + consumer) == []


def test_caller_already_proves_the_only_rejection_cannot_occur() -> None:
    source = """MODES = ("local", "preview")

def select(mode: str) -> str:
    if mode not in MODES:
        raise ValueError("unsupported mode")
    return mode

def render(mode: str, ready: bool) -> str:
    if ready and mode in MODES:
        try:
            return select(mode)
        except (ValueError, RuntimeError):
            return "unavailable"
    return "invalid"
"""
    assert PreferResultOverCaughtBuiltinError().check(Path("app/operation.py"), source) == []


def test_counts_only_distinct_rejections_the_caller_catches() -> None:
    source = """def parse(value: str, supported: bool, ready: bool) -> str:
    if not value:
        message = "missing value"
        raise ValueError(message)
    if not supported:
        reason = "missing value"
        raise ValueError(reason)
    if not ready:
        raise RuntimeError("unavailable")
    return value

def load(value: str, supported: bool, ready: bool) -> str:
    try:
        return parse(value, supported, ready)
    except ValueError:
        return "fallback"
"""
    (finding,) = PreferResultOverCaughtBuiltinError().check(Path("app/operation.py"), source)
    assert "`parse` raises ValueError for one rejection" in finding.message
