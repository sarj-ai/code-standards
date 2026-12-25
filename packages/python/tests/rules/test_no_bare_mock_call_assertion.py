from typing import TYPE_CHECKING, Final

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_bare_mock_call_assertion import NoBareMockCallAssertion


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_TEST: Final = """\
def test_welcome(send, store) -> None:
    welcome("sara@example.com", send=send, store=store)
    {assertions}
"""


def _analyze(root: Path, assertions: str, *, filename: str = "tests/test_mailer.py") -> list[Diagnostic]:
    target = root / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_TEST.format(assertions=assertions), encoding="utf-8")
    return analyze([NoBareMockCallAssertion.id], [target])


def test_documented_examples() -> None:
    assert verify_native_rule(NoBareMockCallAssertion, analyze) == 3


@pytest.mark.parametrize(
    ("assertion", "replacement"),
    [
        ("send.assert_called()", "assert_called_with"),
        ("send.assert_called_once()", "assert_called_once_with"),
        ("send.assert_awaited()", "assert_awaited_with"),
        ("send.assert_awaited_once()", "assert_awaited_once_with"),
        ("store.save.assert_called_once()", "assert_called_once_with"),
        ("recorder(store).assert_awaited_once()", "assert_awaited_once_with"),
    ],
)
def test_reports_an_assertion_that_accepts_any_arguments(tmp_path: Path, assertion: str, replacement: str) -> None:
    [diagnostic] = _analyze(tmp_path, assertion)

    assert (diagnostic.line, diagnostic.col, diagnostic.code, diagnostic.severity, diagnostic.fixes) == (
        3,
        5,
        "SARJ811",
        Severity.WARNING,
        (),
    )
    assert f"`{replacement}(...)`" in diagnostic.message


@pytest.mark.parametrize(
    "read",
    [
        'send.assert_called_with("sara")',
        'send.assert_called_once_with("sara")',
        'send.assert_awaited_with("sara")',
        'send.assert_awaited_once_with("sara")',
        'send.assert_any_call("sara")',
        'send.assert_any_await("sara")',
        'send.assert_has_calls([call("sara")])',
        'send.assert_has_awaits([call("sara")])',
        'assert send.call_args.args == ("sara",)',
        'assert send.call_args_list == [call("sara")]',
        'assert send.await_args.args == ("sara",)',
        'assert send.await_args_list == [call("sara")]',
        'assert send.mock_calls == [call("sara")]',
    ],
)
def test_stays_silent_when_the_same_test_reads_the_arguments_of_that_mock(tmp_path: Path, read: str) -> None:
    assert _analyze(tmp_path, f"send.assert_called_once()\n    {read}") == []


@pytest.mark.parametrize(
    "assertions",
    [
        pytest.param(
            "store.save.assert_called_once()\n    assert store.mock_calls == [call.save('sara')]",
            id="parent-mock-calls",
        ),
        pytest.param(
            "store.save.assert_called_once()\n    assert store.method_calls == [call.save('sara')]",
            id="parent-method-calls",
        ),
        pytest.param(
            "send.assert_called_once()\n    def check():\n        assert send.mock_calls == [call()]\n    check()",
            id="read-in-a-nested-function",
        ),
        pytest.param(
            "def check():\n        send.assert_called_once()\n    check()\n    assert send.mock_calls == [call()]",
            id="bare-in-a-nested-function-read-outside",
        ),
        pytest.param(
            "store.rows.save.assert_called_once()\n    assert store.mock_calls == [call.rows.save('sara')]",
            id="grandparent-mock-calls",
        ),
        pytest.param("with pytest.raises(AssertionError):\n        send.assert_called_once()", id="expected-failure"),
        pytest.param("with raises(AssertionError):\n        send.assert_called_once()", id="imported-raises"),
        pytest.param(
            "with self.assertRaises(AssertionError):\n        send.assert_called_once()", id="unittest-expected-failure"
        ),
        pytest.param("result = send.assert_called_once()", id="not-a-statement"),
        pytest.param("send.assert_called_once(1)", id="positional-argument-fails-at-run-time"),
        pytest.param("send.assert_called_once(times=1)", id="keyword-argument-fails-at-run-time"),
        pytest.param("send.assert_called_once\n    send.assert_not_called()", id="another-assertion-name"),
    ],
)
def test_stays_silent_when_nothing_is_claimed_or_the_parent_records_the_call(tmp_path: Path, assertions: str) -> None:
    assert _analyze(tmp_path, assertions) == []


@pytest.mark.parametrize(
    "assertions",
    [
        pytest.param(
            'send.assert_called_once()\n    store.save.assert_called_once_with("sara")', id="arguments-of-another-mock"
        ),
        pytest.param(
            'store.save.assert_called_once()\n    assert store.load.call_args.args == ("sara",)',
            id="arguments-of-another-attribute",
        ),
        pytest.param("send.assert_called_once()\n    send.call_args = None", id="call-args-written-not-read"),
        pytest.param(
            "store.save.assert_called_once()\n    store.mock_calls = []", id="parent-mock-calls-written-not-read"
        ),
        pytest.param(
            "send.assert_called_once()\n    assert send.method_calls == []", id="method-calls-omit-the-direct-call"
        ),
        pytest.param(
            "send.assert_called_once()\n    with pytest.raises(ValueError):\n        run()", id="another-error"
        ),
        pytest.param(
            "send.assert_called_once()\n    assert send.now.mock_calls == [call('sara')]", id="child-mock-calls"
        ),
        pytest.param("send.assert_called_once()\n    assert send.call_count == 1", id="call-count-only"),
    ],
)
def test_reports_when_only_another_mock_has_its_arguments_checked(tmp_path: Path, assertions: str) -> None:
    assert [diagnostic.line for diagnostic in _analyze(tmp_path, assertions)] == [3]


def test_reports_each_test_separately(tmp_path: Path) -> None:
    target = tmp_path / "tests/test_mailer.py"
    target.parent.mkdir()
    target.write_text(
        "def test_first(send) -> None:\n    send.assert_called_once()\n\n\n"
        'def test_second(send) -> None:\n    send.assert_called_once_with("sara")\n\n\n'
        "class TestMailer:\n    def test_third(self, send) -> None:\n        send.assert_awaited()\n",
        encoding="utf-8",
    )

    assert [diagnostic.line for diagnostic in analyze([NoBareMockCallAssertion.id], [target])] == [2, 11]


def test_ignores_production_code_and_module_level_statements(tmp_path: Path) -> None:
    assert _analyze(tmp_path, "send.assert_called_once()", filename="app/mailer.py") == []
    target = tmp_path / "tests/test_module.py"
    target.parent.mkdir()
    target.write_text("send.assert_called_once()\n", encoding="utf-8")

    assert analyze([NoBareMockCallAssertion.id], [target]) == []


_RECORDER: Final = (
    "class Counter:\n    def assert_awaited_once(self) -> None:\n        {body}\n\n\n"
    "def test_download(counter) -> None:\n    counter.assert_awaited_once()\n"
)


def _recorder_lines(root: Path, body: str) -> list[int]:
    target = root / "tests/test_counter.py"
    target.parent.mkdir()
    target.write_text(_RECORDER.format(body=body), encoding="utf-8")
    return [diagnostic.line for diagnostic in analyze([NoBareMockCallAssertion.id], [target])]


def test_stays_silent_in_a_module_with_a_hand_written_recorder(tmp_path: Path) -> None:
    assert _recorder_lines(tmp_path, "assert self.count == 1") == []


@pytest.mark.parametrize("stub", ["...", "pass", "raise NotImplementedError"])
def test_reports_in_a_module_that_only_declares_the_method(tmp_path: Path, stub: str) -> None:
    assert _recorder_lines(tmp_path, stub) == [7]


def test_reports_under_an_expected_error_that_is_no_assertion_error(tmp_path: Path) -> None:
    diagnostics = _analyze(tmp_path, "with pytest.raises(ValueError):\n        send.assert_called_once()")

    assert [diagnostic.line for diagnostic in diagnostics] == [4]
