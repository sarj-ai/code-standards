from typing import TYPE_CHECKING, Final

import pytest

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
        Severity.ERROR,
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


def _plain_diagnostics(root: Path, source: str) -> list[Diagnostic]:
    target = root / "tests/test_delivery.py"
    target.parent.mkdir()
    target.write_text(source, encoding="utf-8")
    return analyze([NoBareMockCallAssertion.id], [target])


@pytest.mark.parametrize(
    ("factory", "assertion", "replacement"),
    [
        ("Mock()", "send.call_count == 1", "assert_called_once_with"),
        ("MagicMock()", "1 == send.call_count", "assert_called_once_with"),
        ("MagicMock(return_value='ok')", "send.call_count == 1", "assert_called_once_with"),
        ("AsyncMock()", "send.await_count == 1", "assert_awaited_once_with"),
        ("AsyncMock()", "1 == send.await_count", "assert_awaited_once_with"),
    ],
)
def test_reports_a_single_call_or_await_without_arguments(
    tmp_path: Path, factory: str, assertion: str, replacement: str
) -> None:
    [diagnostic] = _plain_diagnostics(
        tmp_path,
        "from unittest.mock import Mock, MagicMock, AsyncMock\n"
        "def test_delivery():\n"
        f"    send = {factory}\n"
        "    deliver(send)\n"
        f"    assert {assertion}\n",
    )

    assert (diagnostic.line, diagnostic.col, diagnostic.code, diagnostic.severity, diagnostic.fixes) == (
        5,
        5,
        "SARJ811",
        Severity.ERROR,
        (),
    )
    assert f"`{replacement}(...)`" in diagnostic.message


@pytest.mark.parametrize(
    ("imports", "binding"),
    [
        ("import unittest.mock", "send = unittest.mock.Mock()"),
        ("import unittest.mock as doubles", "send = doubles.MagicMock()"),
        ("from unittest import mock as doubles", "send = doubles.Mock()"),
        ("from unittest.mock import MagicMock as Double", "send: Double = Double()"),
        ("", "from unittest.mock import Mock\n    send = Mock()"),
    ],
)
def test_resolves_direct_mock_imports_in_count_checks(tmp_path: Path, imports: str, binding: str) -> None:
    [diagnostic] = _plain_diagnostics(
        tmp_path,
        f"{imports}\ndef test_delivery():\n    {binding}\n    deliver(send)\n    assert send.call_count == 1\n",
    )

    assert "`call_count == 1`" in diagnostic.message


@pytest.mark.parametrize(
    ("setup", "check"),
    [
        pytest.param("send = router.post('/').respond(200)", "assert send.call_count == 1", id="http-route"),
        pytest.param("send = recorder.Mock()", "assert send.call_count == 1", id="other-module"),
        pytest.param("Mock = Recorder\n    send = Mock()", "assert send.call_count == 1", id="shadow"),
        pytest.param("send = Mock()\n    send = Recorder()", "assert send.call_count == 1", id="rebound"),
        pytest.param("send = Mock()", "assert send.save.call_count == 1", id="child"),
        pytest.param("send = Mock()", "assert send.await_count == 1", id="not-async"),
        pytest.param("send = AsyncMock()", "assert send.call_count == 1", id="async-call-only"),
        pytest.param("send = Mock()", "assert send.call_count == 0", id="zero"),
        pytest.param("send = Mock()", "assert send.call_count == 2", id="many"),
        pytest.param("send = Mock()", "assert send.call_count == True", id="boolean"),
        pytest.param("send = Mock()", "assert send.call_count == 1.0", id="float"),
        pytest.param("send = Mock()", "assert send.call_count >= 1", id="inequality"),
        pytest.param("send = Mock()", "assert send.call_count == 1 == size", id="chain"),
        pytest.param("send = Mock()", "assert send.call_count == 1 or skipped", id="compound"),
        pytest.param("send = Mock()", "assert send.call_count == 1\n    assert send.call_args == call(1)", id="args"),
        pytest.param(
            "send = AsyncMock()", "assert send.await_count == 1\n    send.assert_awaited_with(1)", id="await-args"
        ),
        pytest.param(
            "send = Mock()", "with pytest.raises(AssertionError):\n        assert send.call_count == 1", id="raises"
        ),
    ],
)
def test_ignores_uncertain_or_already_checked_counts(tmp_path: Path, setup: str, check: str) -> None:
    source = (
        "from unittest.mock import Mock, AsyncMock\n"
        "def test_delivery():\n"
        f"    {setup}\n"
        "    deliver(send)\n"
        f"    {check}\n"
    )

    assert _plain_diagnostics(tmp_path, source) == []


@pytest.mark.parametrize(
    "source",
    [
        "def test_delivery(send):\n    assert send.call_count == 1",
        "send = Mock()\ndef test_delivery():\n    assert send.call_count == 1",
        "def test_delivery(Mock):\n    send = Mock()\n    assert send.call_count == 1",
    ],
)
def test_count_requires_a_local_mock_with_an_unshadowed_constructor(tmp_path: Path, source: str) -> None:
    assert _plain_diagnostics(tmp_path, f"from unittest.mock import Mock\n{source}\n") == []


def test_rejects_a_count_only_once_when_the_method_also_checks_it(tmp_path: Path) -> None:
    [diagnostic] = _plain_diagnostics(
        tmp_path,
        "from unittest.mock import Mock\n"
        "def test_delivery():\n"
        "    send = Mock()\n"
        "    deliver(send)\n"
        "    assert send.call_count == 1\n"
        "    send.assert_called_once()\n",
    )

    assert diagnostic.line == 6


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param("send = Mock(side_effect=check)", id="check-on-call"),
        pytest.param("send = Mock(None, check)", id="positional-side-effect"),
        pytest.param("send = Mock(*args)", id="unpacked-arguments"),
        pytest.param("send = Mock(**options)", id="unpacked-options"),
        pytest.param("send = Mock(wraps=deliveries.append)", id="spy"),
        pytest.param("send = Mock()\n    send.side_effect = check", id="assigned-check"),
        pytest.param("send = Mock()\n    send.configure_mock(side_effect=check)", id="configured-check"),
        pytest.param("send = Mock()\n    parent.attach_mock(send, 'send')", id="attached"),
        pytest.param("send = Mock()\n    parent.attach_mock(mock=send, attribute='send')", id="attached-by-keyword"),
        pytest.param("send = Mock()\n    parent.send = send", id="attached-by-assignment"),
        pytest.param("send = Mock()\n    patch('app.send', new=send).start()", id="patch"),
        pytest.param("send = Mock()\n    patch.object(target, 'post', send).start()", id="object-patch"),
        pytest.param("send = Mock()\n    patch.object(send, 'side_effect', check).start()", id="patched-callback"),
    ],
)
def test_skips_counts_when_another_object_can_check_the_arguments(tmp_path: Path, setup: str) -> None:
    source = (
        "from unittest.mock import Mock, patch\n"
        "def test_delivery():\n"
        f"    {setup}\n"
        "    deliver(send)\n"
        "    assert send.call_count == 1\n"
    )

    assert _plain_diagnostics(tmp_path, source) == []


def test_ignores_a_count_expected_to_fail_with_a_specific_message(tmp_path: Path) -> None:
    source = (
        "from unittest.mock import Mock\n"
        "def test_delivery(self):\n"
        "    send = Mock()\n"
        "    deliver(send)\n"
        "    with self.assertRaisesRegex(AssertionError, 'expected one'):\n"
        "        assert send.call_count == 1, 'expected one'\n"
    )

    assert _plain_diagnostics(tmp_path, source) == []


@pytest.mark.parametrize(
    ("setup", "check"),
    [
        ("alias = send", "alias.assert_called_with('receipt')"),
        ("parent = Mock(post=send)", "assert parent.mock_calls == [call.post('receipt')]"),
        ("parent = AsyncMock(post=send)", "assert parent.mock_calls == [call.post('receipt')]"),
        ("service = SimpleNamespace(post=send)", "service.post.assert_called_with('receipt')"),
        ("owner = Mock(**{'post': send})", "assert owner.mock_calls == [call.post('receipt')]"),
        ("owner = Mock()\n    setattr(owner, 'post', send)", "assert owner.method_calls == [call.post('receipt')]"),
        ("registry = {'post': send}", "registry['post'].assert_called_with('receipt')"),
    ],
)
def test_skips_counts_with_indirect_argument_checks(tmp_path: Path, setup: str, check: str) -> None:
    source = (
        "from types import SimpleNamespace\n"
        "from unittest.mock import AsyncMock, Mock, call\n"
        "def test_delivery():\n"
        "    send = Mock()\n"
        f"    {setup}\n"
        "    deliver(send)\n"
        "    assert send.call_count == 1\n"
        f"    {check}\n"
    )

    assert _plain_diagnostics(tmp_path, source) == []


@pytest.mark.parametrize(
    "action",
    [
        pytest.param("deliver(send)\n    verify(send)", id="helper-after-delivery"),
        pytest.param("deliver_and_check(send)", id="local-helper"),
        pytest.param("exercise(send)", id="helper-callback"),
        pytest.param("exercise_by_name(send)", id="helper-setattr"),
        pytest.param("setattr(send, 'side_effect', check)", id="setattr"),
        pytest.param("monkeypatch.setattr(send, 'side_effect', check)", id="monkeypatch"),
        pytest.param("mocker.patch.object(send, 'side_effect', check)", id="pytest-mock"),
        pytest.param("patch.object(send, 'side_effect', check).start()", id="patch"),
        pytest.param("carrier = [send]", id="indirect"),
    ],
)
def test_skips_argument_checks_through_helpers_and_callback_setup(tmp_path: Path, action: str) -> None:
    source = (
        "from unittest.mock import Mock, patch\n"
        "def exercise(callback):\n    callback.side_effect = check\n    deliver(callback)\n"
        "def exercise_by_name(callback):\n    setattr(callback, 'side_effect', check)\n    deliver(callback)\n"
        "def verify(callback):\n    callback.assert_called_with('receipt')\n"
        "def deliver_and_check(callback):\n    deliver(callback)\n    callback.assert_called_with('receipt')\n"
        "def test_delivery():\n"
        "    send = Mock()\n"
        f"    {action}\n"
        "    assert send.call_count == 1\n"
    )

    assert _plain_diagnostics(tmp_path, source) == []


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param("patch('unittest.mock.Mock', Recorder).start()", id="patched-factory"),
        pytest.param("doubles.Mock = Recorder", id="changed-attribute"),
        pytest.param("doubles = Replacement()", id="changed-module"),
        pytest.param("globals()['doubles'] = Replacement()", id="dynamic-rebinding"),
        pytest.param("install(doubles)", id="escaped-namespace"),
    ],
)
def test_skips_ambiguous_mock_constructor_bindings(tmp_path: Path, setup: str) -> None:
    source = (
        "from unittest import mock as doubles\n"
        "from unittest.mock import patch\n"
        "def test_delivery():\n"
        f"    {setup}\n"
        "    send = doubles.Mock()\n"
        "    deliver(send)\n"
        "    assert send.call_count == 1\n"
    )

    assert _plain_diagnostics(tmp_path, source) == []


@pytest.mark.parametrize(
    ("imports", "manager", "action", "indent"),
    [
        ("from unittest import mock", "mock.patch.object(logger, 'warning')", "deliver(logger.warning)", ""),
        ("from unittest import mock", "mock.patch('logging.warning')", "deliver()", ""),
        ("from unittest.mock import patch as replace", "replace('logging.warning')", "deliver()", "    "),
        ("import unittest.mock", "unittest.mock.patch.object(logger, 'warning')", "deliver()", "    "),
    ],
)
def test_reports_only_the_fact_of_a_patched_call(
    tmp_path: Path, imports: str, manager: str, action: str, indent: str
) -> None:
    [diagnostic] = _plain_diagnostics(
        tmp_path,
        f"{imports}\n"
        "def test_delivery():\n"
        f"    with {manager} as warn:\n"
        f"        {action}\n"
        f"    {indent}assert warn.called\n",
    )

    assert (diagnostic.line, diagnostic.col, diagnostic.code, diagnostic.severity, diagnostic.fixes) == (
        5,
        5 + len(indent),
        "SARJ811",
        Severity.ERROR,
        (),
    )
    assert diagnostic.message == (
        "`called` passes for any arguments of the call; assert them with "
        "`assert_any_call(...)` or compare the recorded call in this test"
    )


@pytest.mark.parametrize(
    "manager",
    [
        "other.patch('logging.warning')",
        "mock.patch.multiple('logging', warning=DEFAULT)",
        "mock.patch('logging.warning', recorder)",
        "mock.patch('logging.warning', new_callable=Recorder)",
        "mock.patch('logging.warning', side_effect=check)",
        "mock.patch('logging.warning', wraps=logger.warning)",
        "mock.patch('logging.warning', **options)",
        "mock.patch(path)",
        "mock.patch.object(logger, 'warning', recorder)",
        "mock.patch.object(logger, 'warning', new=recorder)",
        "mock.patch.object(logger, 'warning', **options)",
        "mock.patch.object(logger, method)",
    ],
)
def test_skips_unknown_or_configured_patch_managers(tmp_path: Path, manager: str) -> None:
    source = (
        "from unittest import mock\n"
        "def test_delivery():\n"
        f"    with {manager} as warn:\n"
        "        deliver()\n"
        "    assert warn.called\n"
    )

    assert _plain_diagnostics(tmp_path, source) == []


@pytest.mark.parametrize(
    "extra",
    [
        "warn.assert_any_call('receipt')",
        "alias = warn",
        "verify(warn)",
        "warn = recorder",
        "warn.side_effect = capture",
        "warn.reset_mock()",
        "assert logger.warning.call_args == call('receipt')",
        "assert logger.warning.mock_calls == [call('receipt')]",
        "assert logger.method_calls == [call.warning('receipt')]",
        "assert getattr(logger.warning, 'call_args') == call('receipt')",
        "assert attrgetter('warning.call_args')(logger) == call('receipt')",
        "assert logger.warning._mock_call_args == call('receipt')",
        "assert logger.warning._mock_await_args == call('receipt')",
        "assert logger.warning._mock_await_args_list == [call('receipt')]",
        "match logger.warning:\n            case mock.MagicMock(call_args=args): assert args == call('receipt')",
        "logger.warning.assert_called_with('receipt')",
        "logger.warning.side_effect = check",
        "logger.warning.configure_mock(side_effect=check)",
    ],
)
def test_skips_patch_handles_used_elsewhere_or_checked_through_the_target(tmp_path: Path, extra: str) -> None:
    source = (
        "from unittest import mock\n"
        "def test_delivery():\n"
        "    with mock.patch.object(logger, 'warning') as warn:\n"
        f"        {extra}\n"
        "        deliver()\n"
        "    assert warn.called\n"
    )

    assert _plain_diagnostics(tmp_path, source) == []


@pytest.mark.parametrize(
    "setup",
    [
        "mock = recorder",
        "mock.patch = replacement",
        "from other import mock",
        "install(mock)",
        "globals()['mock'] = recorder",
    ],
)
def test_skips_ambiguous_patch_imports(tmp_path: Path, setup: str) -> None:
    source = (
        "from unittest import mock\n"
        "def test_delivery():\n"
        f"    {setup}\n"
        "    with mock.patch('logging.warning') as warn:\n"
        "        deliver()\n"
        "    assert warn.called\n"
    )

    assert _plain_diagnostics(tmp_path, source) == []


@pytest.mark.parametrize(
    ("helper", "action"),
    [
        ("def verify():\n    logger.warning.assert_any_call('receipt')\ncheck = verify", "check()"),
        ("def verify():\n    logger.warning.assert_any_call('receipt')", "run(verify)"),
        ("def verify():\n    logger.warning.assert_any_call('receipt')\ndef check():\n    verify()", "check()"),
        (
            (
                "class Check:\n    def __enter__(self): pass\n"
                "    def __exit__(self, *exc): logger.warning.assert_any_call('receipt')"
            ),
            "with Check(): deliver()",
        ),
        ("def setup():\n    logger.warning.side_effect = capture\ninstall = setup", "install()"),
        ("class Check:\n    def verify(self): logger.warning.assert_any_call('receipt')", "run(Check().verify)"),
    ],
)
def test_skips_patch_checks_hidden_behind_callbacks(tmp_path: Path, helper: str, action: str) -> None:
    source = (
        "from unittest import mock\n"
        f"{helper}\n"
        "def test_delivery():\n"
        "    with mock.patch.object(logger, 'warning') as warn:\n"
        f"        {action}\n"
        "        deliver()\n"
        "    assert warn.called\n"
    )

    assert _plain_diagnostics(tmp_path, source) == []


@pytest.mark.parametrize(
    "setup",
    [
        "@mock.patch.object(mock.patch, 'object', new=replacement)",
        "@mock.patch.object(provider, 'object', new=replacement)",
        "provider.object = replacement",
        "mock.patch.multiple(mock.patch, object=replacement).start()",
        "setattr(provider, 'object', replacement)",
        "monkeypatch.setattr('unittest.mock.patch', replacement)",
        "@custom_provider",
        "@custom_provider\nclass TestDelivery:",
    ],
)
def test_skips_possible_replacements_of_the_patch_factory(tmp_path: Path, setup: str) -> None:
    indent = "    " if setup.endswith(":") else ""
    source = (
        "from unittest import mock\n"
        "from unittest.mock import patch as provider\n"
        f"{setup}\n"
        f"{indent}def test_delivery():\n"
        f"{indent}    with mock.patch.object(logger, 'warning') as warn:\n"
        f"{indent}        deliver()\n"
        f"{indent}    assert warn.called\n"
    )

    assert _plain_diagnostics(tmp_path, source) == []


def test_skips_patch_sharing_a_with_statement(tmp_path: Path) -> None:
    source = (
        "from unittest import mock\n"
        "def test_delivery():\n"
        "    with mock.patch('logging.warning') as warn, verify_delivery():\n"
        "        deliver()\n"
        "    assert warn.called\n"
    )
    assert _plain_diagnostics(tmp_path, source) == []


def test_skips_replacement_of_the_mock_namespace(tmp_path: Path) -> None:
    source = (
        "import unittest.mock\n"
        "def test_delivery(monkeypatch):\n"
        "    monkeypatch.setattr('unittest.mock', replacement)\n"
        "    with unittest.mock.patch('logging.warning') as warn:\n"
        "        deliver()\n"
        "    assert warn.called\n"
    )
    assert _plain_diagnostics(tmp_path, source) == []
