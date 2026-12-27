import ast
import asyncio
from contextlib import closing
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock  # ruff: ignore[banned-api] — regression tests exercise AsyncMock assertion semantics

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language, relative_path

from sarj_python_lint.__main__ import main
from sarj_python_lint.rules.async_mock_call_without_await_assertion import AsyncMockCallWithoutAwaitAssertion


if TYPE_CHECKING:
    from collections.abc import Coroutine

    from _pytest.capture import CaptureFixture

    from sarj_python_lint.rule_base import Diagnostic, RuleExample


def _check(source: str, path: str = "tests/test_delivery.py") -> list[Diagnostic]:
    return AsyncMockCallWithoutAwaitAssertion().check(Path(path), dedent(source))


@pytest.mark.parametrize("example", tuple(AsyncMockCallWithoutAwaitAssertion.public_examples().values()))
def test_public_examples(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


@pytest.mark.parametrize(
    ("imports", "factory"),
    [
        ("from unittest.mock import AsyncMock", "AsyncMock"),
        ("from unittest.mock import AsyncMock as AM", "AM"),
        ("import unittest.mock as mocks", "mocks.AsyncMock"),
        ("import unittest.mock", "unittest.mock.AsyncMock"),
        ("from unittest import mock", "mock.AsyncMock"),
    ],
)
@pytest.mark.parametrize(
    "assertion", ["assert_called()", "assert_called_once()", "assert_called_with(1)", "assert_called_once_with(1)"]
)
def test_reports_imported_async_mock_calls(imports: str, factory: str, assertion: str) -> None:
    source = f"{imports}\nasync def test_delivery():\n    send = {factory}()\n    await deliver(send)\n    send.{assertion}\n"

    findings = _check(source)

    assert [(item.code, item.line, item.col) for item in findings] == [("SARJ456", 5, 5)]


def test_supports_local_imports_and_unmodified_async_children() -> None:
    source = """
        async def test_delivery():
            from unittest.mock import AsyncMock as AM
            service = AM()
            service.send.return_value = 1
            await deliver(service)
            service.send.assert_called_once()
    """

    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "assertion",
    [
        "send.assert_awaited()",
        "send.assert_awaited_once()",
        "send.assert_awaited_with(1)",
        "send.assert_awaited_once_with(1)",
        "send.assert_any_await(1)",
        "send.assert_has_awaits([call(1)])",
        "send.assert_has_awaits([call(1)], any_order=True)",
        "assert send.await_count == 1",
        "assert send.await_args.args == (1,)",
        "assert send.await_args_list == [call(1)]",
    ],
)
def test_preserves_existing_await_oracles(assertion: str) -> None:
    source = f"from unittest.mock import AsyncMock\nasync def test_delivery():\n    send = AsyncMock()\n    send.assert_called_once_with(1)\n    {assertion}\n"

    assert _check(source) == []


@pytest.mark.parametrize(
    "body",
    [
        "send = fixture\nsend.assert_called_once()",
        "send = AsyncMock\nsend.assert_called_once()",
        "send = AsyncMock(spec=Service)\nsend.sync_method.assert_called_once()",
        "send = AsyncMock(Service)\nsend.sync_method.assert_called_once()",
        "send = AsyncMock(**options)\nsend.assert_called_once()",
        "send = AsyncMock()\nsend = fixture\nsend.assert_called_once()",
        "send = AsyncMock()\nif flag:\n    send = fixture\nsend.assert_called_once()",
        "send = AsyncMock()\nsend.reset_mock()\nsend.assert_called_once()",
        "send = AsyncMock()\nsend.configure_mock(child=fixture)\nsend.child.assert_called_once()",
        "send = AsyncMock()\nsend.child = fixture\nsend.child.assert_called_once()",
        "send = AsyncMock()\nsetattr(send, 'child', fixture)\nsend.child.assert_called_once()",
        "send = AsyncMock()\nalias = send\nalias.reset_mock()\nsend.assert_called_once()",
        "send = AsyncMock()\nalias = send.child\nalias.reset_mock()\nsend.child.assert_called_once()",
        "send = AsyncMock()\naliases = [send]\naliases[0].reset_mock()\nsend.assert_called_once()",
        "global send\nsend = AsyncMock()\nsend.assert_called_once()",
        "send = AsyncMock()\nsend.return_value.assert_called_once()",
        "send = AsyncMock()\nsend.assert_not_called()",
        "send = AsyncMock()\nsend.assert_has_calls([])",
        "send = AsyncMock()\ndef helper():\n    send.assert_called_once()",
        "send = AsyncMock()\nsend.assert_called_once = custom_assertion\nsend.assert_called_once()",
        "send = AsyncMock()\nsend.child.reset_mock()\nsend.child.assert_called_once()",
    ],
)
def test_abstains_from_ambiguous_provenance_and_control_flow(body: str) -> None:
    source = "from unittest.mock import AsyncMock\nasync def test_delivery():\n" + "\n".join(
        f"    {line}" for line in body.splitlines()
    )

    assert _check(source) == []


@pytest.mark.parametrize("shadow", ["AsyncMock = custom", "def AsyncMock(): pass"])
def test_ignores_shadowed_constructor(shadow: str) -> None:
    source = f"from unittest.mock import AsyncMock\n{shadow}\nasync def test_delivery():\n    send = AsyncMock()\n    send.assert_called_once()\n"

    assert _check(source) == []


_CAPTURE_PROVENANCE_CASES = (
    EvaluationCase(
        "module-constructor-capture",
        Language.PYTHON,
        "from unittest.mock import AsyncMock\nmatch provider:\n    case AsyncMock:\n        pass\nasync def test_delivery():\n    send = AsyncMock()\n    send.assert_called_once()\n",
    ),
    EvaluationCase(
        "local-constructor-capture",
        Language.PYTHON,
        "from unittest.mock import AsyncMock\nasync def test_delivery(provider):\n    match provider:\n        case AsyncMock:\n            pass\n    send = AsyncMock()\n    send.assert_called_once()\n",
    ),
    EvaluationCase(
        "mock-instance-capture",
        Language.PYTHON,
        "from unittest.mock import AsyncMock\nasync def test_delivery(provider):\n    send = AsyncMock()\n    match provider:\n        case send:\n            pass\n    send.assert_called_once()\n",
    ),
    EvaluationCase(
        "mock-instance-definition",
        Language.PYTHON,
        "from unittest.mock import AsyncMock\nasync def test_delivery():\n    send = AsyncMock()\n    @custom_double\n    def send():\n        pass\n    send.assert_called_once()\n",
    ),
    EvaluationCase(
        "unrelated-capture-keeps-warning",
        Language.PYTHON,
        "from unittest.mock import AsyncMock\nasync def test_delivery(provider):\n    send = AsyncMock()\n    match provider:\n        case other:\n            pass\n    send.assert_called_once()\n",
        ExpectedOutcome.MATCH,
    ),
)


@pytest.mark.parametrize(
    "case", _CAPTURE_PROVENANCE_CASES, ids=tuple(case.case_id for case in _CAPTURE_PROVENANCE_CASES)
)
def test_async_mock_assertion_requires_unchanged_provenance(case: EvaluationCase) -> None:
    assert bool(_check(case.source)) is (case.expected is ExpectedOutcome.MATCH)


def test_ignores_rebound_module_constructor() -> None:
    source = """
        import unittest.mock as mocks
        mocks.AsyncMock = custom
        async def test_delivery():
            send = mocks.AsyncMock()
            send.assert_called_once()
    """

    assert _check(source) == []


def test_ignores_fixture_even_when_its_name_starts_with_test() -> None:
    source = """
        import pytest
        from unittest.mock import AsyncMock
        @pytest.fixture()
        def test_delivery():
            send = AsyncMock()
            send.assert_called_once()
    """

    assert _check(source) == []


@pytest.mark.parametrize("assertion", ["assert_awaited_once()", "assert_any_await(1)", "assert_has_awaits([call(1)])"])
def test_does_not_treat_another_mock_or_a_conditional_await_assertion_as_coverage(assertion: str) -> None:
    source = f"""
        from unittest.mock import AsyncMock
        async def test_delivery():
            first = AsyncMock()
            second = AsyncMock()
            first.assert_called_once()
            second.{assertion}
            if flag:
                first.{assertion}
    """

    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "path", ["tests/helpers.py", "tests/conftest.py", "src/delivery.py", "tests/test_delivery.pyi"]
)
def test_ignores_non_test_modules(path: str) -> None:
    source = "from unittest.mock import AsyncMock\ndef test_delivery():\n    send = AsyncMock()\n    send.assert_called_once()\n"

    assert _check(source, path) == []


def test_ignores_generated_and_malformed_source() -> None:
    assert (
        _check(
            "# @generated\nfrom unittest.mock import AsyncMock\ndef test_delivery():\n    send = AsyncMock()\n    send.assert_called_once()\n"
        )
        == []
    )
    assert _check("def test_delivery(:") == []


def test_reports_one_diagnostic_for_redundant_call_assertions() -> None:
    source = """
        from unittest.mock import AsyncMock
        class TestDelivery:
            async def test_delivery(self):
                send = AsyncMock(spec=Service)
                send.assert_called()
                send.assert_called_once()
    """

    assert len(_check(source)) == 1


@pytest.mark.parametrize("suppression", ["", "  # sarj-noqa: SARJ456 — contract checks scheduling before awaiting"])
def test_cli_blocks_uncovered_calls_and_supports_scheduling_exceptions(
    tmp_path: Path, capsys: CaptureFixture[str], suppression: str
) -> None:
    source = f"from unittest.mock import AsyncMock\ndef test_schedules():\n    send = AsyncMock()\n    schedule(send)\n    send.assert_called_once(){suppression}\n"
    path = tmp_path / "test_delivery.py"
    path.write_text(source)

    assert main(["check", "--rule", "async-mock-call-without-await-assertion", str(path)]) == (0 if suppression else 1)
    output = capsys.readouterr()
    assert output.out.count("SARJ456 ") == (0 if suppression else 1)
    assert not output.err


async def _send(item: str) -> None:
    raise NotImplementedError(item)


def test_call_assertion_does_not_prove_an_await() -> None:
    send = AsyncMock(spec_set=_send)
    with closing(send("item")):  # pyright: ignore[reportAny] — AsyncMock's stub returns Any
        send.assert_called_once_with(
            "item"
        )  # sarj-noqa: SARJ456 — reproduction proves call assertions accept dropped coroutines
        with pytest.raises(AssertionError, match="Awaited 0 times"):
            send.assert_awaited_once_with("item")


def test_await_assertion_does_not_replace_call_count_coverage() -> None:
    send = AsyncMock(spec_set=_send)
    completed: Coroutine[object, object, object] = send("item")  # pyright: ignore[reportAny] — AsyncMock's stub returns Any
    asyncio.run(completed)
    with closing(send("extra")):  # pyright: ignore[reportAny] — AsyncMock's stub returns Any
        send.assert_awaited_once_with("item")
        with pytest.raises(AssertionError, match="Called 2 times"):
            send.assert_called_once_with("item")


@pytest.mark.parametrize(
    "condition",
    [
        "send.called",
        "send.called is True",
        "send.call_count",
        "send.call_count == 2",
        "2 == send.call_count",
        "send.call_count > 0",
        "1 <= send.call_count",
        "send.call_count != 0",
        "send.call_count >= 0.5",
        "send.called and enabled",
        "send.called or send.call_count > 0",
    ],
)
def test_positive_call_state_requires_await_evidence(condition: str) -> None:
    source = (
        f"from unittest.mock import AsyncMock\nasync def test_send():\n    send = AsyncMock()\n    assert {condition}\n"
    )
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "condition",
    [
        "send.call_args.args == ('done', 3)",
        "send.call_args.args[-1] == 3",
        "expected == send.call_args.args[0]",
    ],
)
def test_positional_call_equality_requires_await_evidence(condition: str) -> None:
    case = _assertion_case("positional-call", f"assert {condition}", ExpectedOutcome.MATCH)
    [finding] = _check(case.source)
    assert (finding.code, finding.line, finding.col) == ("SARJ456", 4, case.source.splitlines()[3].index("send") + 1)


def test_branch_positional_equality_requires_await_evidence_for_both_mocks() -> None:
    body = "other = AsyncMock()\nif enabled:\n    assert send.call_args.args == other.call_args.args"
    case = _assertion_case("branch-positional-calls", body, ExpectedOutcome.MATCH)
    findings = _check(case.source)
    assert [(item.code, item.line, item.col) for item in findings] == [("SARJ456", 6, 16), ("SARJ456", 6, 39)]


def test_context_alias_for_another_patch_does_not_cover_positional_calls() -> None:
    body = (
        "with patch.object(service, 'log') as log, patch.object(service, 'send', send):\n"
        "    await dispatch(service.send)\n"
        "    log.assert_awaited_once()\n"
        "assert send.call_args.args == ('item',)"
    )
    case = _assertion_case("unaliased-mock", body, ExpectedOutcome.MATCH)
    [finding] = _check(case.source)
    assert (finding.code, finding.line) == ("SARJ456", 7)


def test_positional_call_equality_preserves_evidence_and_exclusions(subtests: pytest.Subtests) -> None:
    for body in (
        "assert send.call_args.args == expected\nassert send.await_args.args == expected",
        "assert send.call_args.args[0] == send.await_args.args[0]",
        "assert send.call_args.args[-1] == 3\nsend.assert_awaited_once_with('done', 3)",
        "assert send.call_args.args == expected\nfirst = send.await_args_list[0]\nassert first.args == expected",
        "assert send.call_args.args == expected\nstatus: str = send.await_args.args[0]\nassert status == 'done'",
        "assert send.call_args.args == expected\nif send.await_args.args != expected:\n    raise AssertionError",
        "assert send.call_args.args == args\nrows = [c.args for c in send.await_args_list]\nassert rows == [args]",
        "assert send.call_args.args == expected\nself.assertEqual(send.await_count, 1)",
        "assert send.call_args.args == expected\nhistory = tuple(send.await_args_list)\nassert history == (call(1),)",
        "assert send.call_args.args == expected\nassert send.assert_awaited_once_with('item') is None",
        "stack.callback(send.assert_awaited_once_with, 'item')\nassert send.call_args.args == ('item',)",
        (
            "with patch.object(service, 'send', send) as handler:\n"
            "    await dispatch(service.send)\n"
            "    handler.assert_awaited_once_with('item')\n"
            "assert send.call_args.args == ('item',)"
        ),
        "with context():\n    send.assert_awaited_once()\nassert send.call_args.args == expected",
        "if enabled:\n    assert send.await_args.args == expected\nassert send.call_args.args == expected",
        "assert send.child.call_args.args == expected",
        "assert send.call_args.args == expected or enabled",
        "assert send.call_args is None",
        "assert send.call_args == expected",
        "assert send.call_args.args != expected",
        "assert send.other.args == expected",
        "assert send.call_args.other[0] == expected",
        "send.call_args = custom\nassert send.call_args.args == expected",
        "send._mock_call_args = call('item')\nassert send.call_args.args == ('item',)",
        "mp.setattr(send, 'call_args', call('item'))\nassert send.call_args.args == ('item',)",
        "mp.delattr(send, 'call_args')\nassert send.call_args.args == expected",
        "send.reset_mock()\nassert send.call_args.args == expected",
        "assert send.call_args.args == expected  # sarj-noqa: SARJ456 -- scheduling only",
    ):
        with subtests.test(body=body):
            case = _assertion_case("excluded-positional-call", body, ExpectedOutcome.NO_MATCH)
            assert _check(case.source) == []


@pytest.mark.parametrize(
    "body",
    [
        "assert send.await_count >= 0",
        "assert send.await_args_list is not None",
        "assert len(send.await_args_list) >= 0",
        "assert send.await_args is None",
        "send.assert_has_awaits([])",
        "other = AsyncMock()\nfirst = other.await_args_list[0]\nassert first.args == expected",
        "status = send.child.await_args.args[0]\nassert status == 'done'",
    ],
)
def test_unrelated_or_vacuous_history_reads_do_not_cover_positional_calls(body: str) -> None:
    case = _assertion_case(
        "uncovered-positional-call", f"assert send.call_args.args == expected\n{body}", ExpectedOutcome.MATCH
    )
    [finding] = _check(case.source)
    assert (finding.code, finding.line) == ("SARJ456", 4)


@pytest.mark.parametrize(
    ("body", "line", "col"),
    [
        ("send.call_args = None\nassert send.call_args is None and send.call_count == 1", 5, 39),
        ("assert send.call_args.args == expected\nassert send.called", 5, 12),
        ("assert send.call_args.args == expected\nif enabled:\n    send.assert_called_once()", 6, 9),
        ("status = send.await_args.args[0]\nassert send.called", 5, 12),
    ],
)
def test_positional_checks_preserve_existing_diagnostics(body: str, line: int, col: int) -> None:
    case = _assertion_case("existing-assertion", body, ExpectedOutcome.MATCH)
    [finding] = _check(case.source)
    assert (finding.line, finding.col) == (line, col)


@pytest.mark.parametrize(
    "condition",
    [
        "send.call_count == 0",
        "send.call_count >= 0",
        "send.call_count < 2",
        "not send.called",
        "send.called is False",
        "send.called or enabled",
        "send.call_count != -1",
        "send.call_count > -0.5",
    ],
)
def test_nonpositive_call_state_is_not_a_positive_call_contract(condition: str) -> None:
    source = (
        f"from unittest.mock import AsyncMock\nasync def test_send():\n    send = AsyncMock()\n    assert {condition}\n"
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "oracle",
    [
        "assert send.await_count >= 0",
        "assert send.await_count == 0",
        "assert send.await_count >= 0.0",
        "assert send.await_count > -0.5",
        "assert send.await_count >= -1",
        "assert send.await_count is not None",
        "assert send.await_args_list is not None",
        "assert len(send.await_args_list) >= 0",
        "assert 0 <= len(send.await_args_list)",
        "assert send.await_count > 0 or send.await_args_list is not None",
        "assert send.await_args is None",
        "assert send.await_args_list == []",
        "assert send.await_count > 0 or enabled",
        "send.assert_has_awaits([])",
    ],
)
def test_nonpositive_await_state_does_not_cover_positive_calls(oracle: str) -> None:
    source = f"from unittest.mock import AsyncMock\nasync def test_send():\n    send = AsyncMock()\n    send.assert_called_once()\n    {oracle}\n"
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "condition",
    [
        "send.await_count",
        "send.await_count > 0",
        "1 <= send.await_count",
        "send.await_args is not None",
        "send.await_args_list",
        "send.await_args_list != []",
        "send.await_count > 0 and enabled",
        "send.await_count == 1 or send.await_args is not None",
        "send.await_count >= 0.5",
        "len(send.await_args_list) > +0",
        "1 <= len(send.await_args_list)",
        "not len(send.await_args_list) == 0",
    ],
)
def test_positive_await_state_covers_call_counts(condition: str) -> None:
    source = f"from unittest.mock import AsyncMock\nasync def test_send():\n    send = AsyncMock()\n    assert send.call_count == 1\n    assert {condition}\n"
    assert _check(source) == []


@pytest.mark.parametrize(
    ("module_setup", "parameters", "local_setup"),
    [
        pytest.param("len = custom_length\n", "", "", id="module-binding"),
        pytest.param("", "len", "", id="fixture-parameter"),
        pytest.param("", "", "    len = custom_length\n", id="local-binding"),
        pytest.param("from helpers import len\n", "", "", id="imported-function"),
        pytest.param("import builtins\n", "", "", id="builtin-namespace-access"),
    ],
)
def test_custom_length_semantics_remain_unresolved(module_setup: str, parameters: str, local_setup: str) -> None:
    source = (
        f"from unittest.mock import AsyncMock\n{module_setup}async def test_send({parameters}):\n"
        f"    send = AsyncMock()\n{local_setup}    send.assert_called_once()\n"
        "    assert len(send.await_args_list) >= 0\n"
    )
    assert _check(source) == []


def test_numeric_call_state_preserves_async_child_provenance_and_suppression() -> None:
    source = "from unittest.mock import AsyncMock\nasync def test_send():\n    store = AsyncMock()\n    assert store.upsert.call_count == 2\n"
    assert len(_check(source)) == 1
    assert _check(source.replace("AsyncMock()", "AsyncMock(spec=Store)")) == []
    assert _check(source.replace("== 2", "== 2  # sarj-noqa: SARJ456 -- scheduling before execution")) == []


def test_unawaited_call_satisfies_numeric_call_assertion_and_nonpositive_await_check() -> None:
    send = AsyncMock(spec_set=_send)
    with closing(send("item")):  # pyright: ignore[reportAny] -- runtime AsyncMock reproduction
        assert send.call_count == 1  # sarj-noqa: SARJ456 -- demonstrate a dropped coroutine
        assert send.await_count >= 0
        assert send.await_count == 0
        assert send.await_count is not None
        assert send.await_args_list is not None
        assert len(send.await_args_list) >= 0
        assert send.await_count >= 0.0


@pytest.mark.parametrize(
    "oracle",
    [
        "assert not send.await_count == 0",
        "assert not send.await_args is None",
        "send.assert_has_awaits(calls=[call(1)])",
    ],
)
def test_equivalent_positive_await_oracles_remain_valid(oracle: str) -> None:
    source = f"from unittest.mock import AsyncMock\nasync def test_send():\n    send = AsyncMock()\n    assert send.call_count == 1\n    {oracle}\n"
    assert _check(source) == []


def test_two_mock_counts_on_one_line_have_distinct_locations() -> None:
    source = "from unittest.mock import AsyncMock\nasync def test_send():\n    first = AsyncMock()\n    second = AsyncMock()\n    assert first.call_count == 1 and second.called\n"
    findings = _check(source)
    assert len(findings) == 2
    assert len({(item.line, item.col) for item in findings}) == 2


@pytest.mark.parametrize("state", ["call_count", "called", "await_count", "await_args", "await_args_list"])
def test_replaced_call_or_await_state_is_not_inferred(state: str) -> None:
    source = f"from unittest.mock import AsyncMock\nasync def test_send():\n    send = AsyncMock()\n    send.{state} = custom\n    assert send.call_count == 1\n"
    assert _check(source) == []


def _assertion_case(case_id: str, body: str, expected: ExpectedOutcome) -> EvaluationCase:
    source = "from unittest.mock import AsyncMock, call\nasync def test_delivery():\n    send = AsyncMock()\n"
    source += "\n".join(f"    {line}" for line in body.splitlines()) + "\n"
    return EvaluationCase(case_id, Language.PYTHON, source, expected, relative_path("tests/test_delivery.py"))


ASYNC_CALL_STATE_CASES = (
    *(
        _assertion_case(case_id, f"assert {condition}", ExpectedOutcome.MATCH)
        for case_id, condition in (
            ("positive-count-negated-zero", "not send.call_count == 0"),
            ("positive-count-negated-bound", "not send.call_count < 1"),
            ("positive-called-equality", "send.called == True"),
            ("positive-called-reversed", "True == send.called"),
            ("positive-called-not-false", "send.called != False"),
            ("positive-called-negated-false", "not send.called == False"),
            ("positive-called-negated-bare", "not not send.called"),
        )
    ),
    *(
        _assertion_case(case_id, f"assert {condition}", ExpectedOutcome.NO_MATCH)
        for case_id, condition in (("dynamic-call-count", "send.call_count == expected_count"),)
    ),
    *(
        _assertion_case(case_id, f"send.assert_called_once()\n{oracle}", ExpectedOutcome.MATCH)
        for case_id, oracle in (
            ("empty-awaits-tuple", "send.assert_has_awaits(())"),
            ("empty-awaits-keyword-list", "send.assert_has_awaits(calls=[])"),
            ("empty-awaits-keyword-tuple", "send.assert_has_awaits(calls=(), any_order=True)"),
            ("await-or-another-reference", "other = AsyncMock()\nassert send.await_count > 0 or other.await_count > 0"),
        )
    ),
    *(
        _assertion_case(case_id, f"send.assert_called_once()\n{oracle}", ExpectedOutcome.NO_MATCH)
        for case_id, oracle in (
            ("dynamic-await-list-equality", "assert send.await_args_list == expected"),
            ("starred-await-list-equality", "assert send.await_args_list == [*expected]"),
            ("dynamic-await-count-equality", "assert send.await_count == expected_count"),
        )
    ),
    *(
        _assertion_case(case_id, f"assert send.call_count == 1\n{oracle}", ExpectedOutcome.NO_MATCH)
        for case_id, oracle in (
            ("boolean-await-count", "assert send.await_count == True"),
            ("boolean-await-count-reversed", "assert True == send.await_count"),
            ("await-and-unrelated", "assert enabled and send.await_count > 0"),
            ("expected-awaits-local", "expected = [call(1)]\nsend.assert_has_awaits(expected)"),
            ("expected-awaits-unresolved", "send.assert_has_awaits(expected)"),
            ("expected-awaits-keyword-unresolved", "send.assert_has_awaits(calls=expected)"),
            ("expected-awaits-starred", "send.assert_has_awaits([*expected])"),
            ("expected-awaits-keyword-starred", "send.assert_has_awaits(calls=(*expected,))"),
            ("expected-awaits-star-arguments", "send.assert_has_awaits(*arguments)"),
        )
    ),
)


@pytest.mark.parametrize("case", ASYNC_CALL_STATE_CASES, ids=[case.case_id for case in ASYNC_CALL_STATE_CASES])
def test_labeled_call_and_await_evidence(case: EvaluationCase) -> None:
    findings = _check(case.source, case.path.as_posix())
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)


@pytest.mark.parametrize(
    "body",
    [
        "alias = send\nassert alias.call_count == 1",
        "send = fixture\nassert send.call_count == 1",
        "send.reset_mock()\nassert send.called",
        "def helper():\n    assert send.called",
        "send.child = replacement\nassert send.child.call_count == 1",
    ],
)
def test_numeric_call_state_preserves_provenance_and_scope_exclusions(body: str) -> None:
    case = _assertion_case("excluded-provenance", body, ExpectedOutcome.NO_MATCH)
    assert _check(case.source) == []


def test_numeric_call_fixture_is_excluded() -> None:
    source = "from unittest.mock import AsyncMock\nimport pytest\n@pytest.fixture\ndef test_delivery():\n    send = AsyncMock()\n    assert send.call_count == 1\n"
    assert _check(source) == []


def test_same_module_fixture_return_is_not_inferred() -> None:
    source = """
        import pytest
        from unittest.mock import AsyncMock
        @pytest.fixture
        def send():
            return AsyncMock()
        async def test_delivery(send):
            assert send.call_count == 1
    """
    assert _check(source) == []


def test_redundant_numeric_and_method_assertions_deduplicate() -> None:
    case = _assertion_case(
        "duplicate-call-evidence",
        "assert send.call_count == 1\nsend.assert_called_once()\nassert send.called",
        ExpectedOutcome.MATCH,
    )
    assert len(_check(case.source)) == 1


@pytest.mark.parametrize("suppressed", [False, True])
def test_numeric_call_cli_blocks_unless_suppressed(
    tmp_path: Path, capsys: CaptureFixture[str], *, suppressed: bool
) -> None:
    suffix = "  # sarj-noqa: SARJ456 -- checks scheduling before execution" if suppressed else ""
    case = _assertion_case("numeric-warning", f"assert send.call_count == 1{suffix}", ExpectedOutcome.MATCH)
    path = tmp_path / "test_delivery.py"
    path.write_text(case.source)
    assert main(["check", "--rule", "async-mock-call-without-await-assertion", str(path)]) == (0 if suppressed else 1)
    output = capsys.readouterr()
    assert output.out.count("SARJ456 ") == (0 if suppressed else 1)
    assert not output.err


@pytest.mark.parametrize(
    "receiver",
    [
        "send.called",
        "send. called",
        "send . called",
        "send.\tcalled",
        "(send.\n        called)",
        "send.\\\n        called",
    ],
)
def test_positive_called_state_uses_native_attribute_grammar(receiver: str) -> None:
    source = (
        "from unittest.mock import AsyncMock\nasync def test_delivery():\n"
        "    send = AsyncMock()\n    pending = send()\n    pending.close()\n"
        f"    assert {receiver}\n"
    )
    ordinary = source.replace(receiver, "send.called")
    assert ast.dump(ast.parse(source)) == ast.dump(ast.parse(ordinary))
    [diagnostic] = _check(source)
    attribute = next(
        node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Attribute) and node.attr == "called"
    )
    assert (diagnostic.line, diagnostic.col) == (attribute.lineno, attribute.col_offset + 1)
    send = AsyncMock()
    pending: Coroutine[object, object, object] = send()  # pyright: ignore[reportAny] -- native AsyncMock returns a coroutine through its untyped stub.
    pending.close()
    assert send.called is True  # sarj-noqa: SARJ456 -- prove a dropped coroutine records a call.
    assert send.call_count == 1
    assert send.await_count == 0


@pytest.mark.parametrize(
    "body",
    [
        "send = AsyncMock()\nassert not send. called",
        "send = AsyncMock()\nassert send. called is False",
        "send = AsyncMock()\nassert send. called == expected",
        "send = AsyncMock()\nassert send. called\nsend.assert_awaited_once()",
        "send = AsyncMock()\nsend = fixture\nassert send. called",
        "send = fixture\nassert send. called",
        "send = AsyncMock()\ncalled = 'unrelated string data'",
    ],
)
def test_called_hint_preserves_semantic_boundaries(body: str) -> None:
    source = "from unittest.mock import AsyncMock\nasync def test_delivery():\n" + "\n".join(
        f"    {line}" for line in body.splitlines()
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "body",
    [
        "send = AsyncMock()\nif flag:\n    send.assert_called_once()",
        "if enabled:\n    assert send.call_count == 1",
        "send = AsyncMock()\nif enabled:\n    assert send. called",
    ],
)
def test_reports_previously_excluded_branch_call_oracles(body: str) -> None:
    setup = "    send = AsyncMock()\n" if body.startswith("if ") else ""
    source = (
        "from unittest.mock import AsyncMock\nasync def test_delivery():\n"
        + setup
        + "\n".join(f"    {line}" for line in body.splitlines())
    )
    [diagnostic] = _check(source)
    assert diagnostic.code == "SARJ456"


@pytest.mark.parametrize(
    ("body", "line"),
    [
        ("if enabled:\n    queue.send.assert_called_once()", 7),
        ("if enabled:\n    pass\nelse:\n    assert queue.call_count == 1", 9),
        ("if enabled:\n    pass\nelif fallback:\n    assert queue.call_count == 1", 9),
        ("if enabled:\n    if ready:\n        queue.send.assert_called_once()", 8),
    ],
)
def test_reports_branch_call_oracles_at_the_assertion(body: str, line: int) -> None:
    source = """
        from unittest.mock import AsyncMock
        async def test_delivery(enabled):
            queue = AsyncMock()
            await deliver(queue)
    """
    source = dedent(source) + "\n".join(f"    {statement}" for statement in body.splitlines())
    [diagnostic] = _check(source)
    assert (diagnostic.code, diagnostic.line) == ("SARJ456", line)


@pytest.mark.parametrize(
    "body",
    [
        "if enabled:\n    queue.send.assert_called_once()\n    queue.send.assert_awaited_once()",
        "if enabled:\n    queue.send.assert_called_once()\nqueue.send.assert_awaited_once()",
        "if enabled:\n    queue.send.assert_called_once()\nwith context():\n    queue.send.assert_awaited_once()",
        "with pytest.raises(AssertionError):\n    queue.send.assert_called_once()",
        "try:\n    queue.send.assert_called_once()\nexcept AssertionError:\n    pass",
        "for item in items:\n    queue.send.assert_called_once()",
        "while enabled:\n    queue.send.assert_called_once()",
        "match enabled:\n    case True:\n        queue.send.assert_called_once()",
        "if enabled:\n    assert not queue.called",
        "if enabled:\n    with context():\n        queue.send.assert_called_once()",
        "with context():\n    if enabled:\n        queue.send.assert_called_once()",
        "if enabled:\n    def helper():\n        queue.send.assert_called_once()",
        "if enabled:\n    queue.send.assert_called_once()\nqueue.reset_mock()",
        "alias = queue\nif enabled:\n    queue.send.assert_called_once()",
    ],
)
def test_branch_call_oracles_preserve_await_evidence_and_scope(body: str) -> None:
    source = "from unittest.mock import AsyncMock\nasync def test_delivery(enabled):\n    queue = AsyncMock()\n"
    source += "\n".join(f"    {line}" for line in body.splitlines())
    assert _check(source) == []


def test_top_level_call_oracle_keeps_priority_over_branch_oracles() -> None:
    source = """
        from unittest.mock import AsyncMock
        async def test_delivery(enabled):
            queue = AsyncMock()
            if enabled:
                queue.send.assert_called_once()
            queue.send.assert_called_once()
    """
    [diagnostic] = _check(source)
    assert (diagnostic.code, diagnostic.line) == ("SARJ456", 7)
