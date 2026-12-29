from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.mock_without_spec import MockWithoutSpec
from tests.illustrative_examples import illustrative_examples


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


TEST_PATH = "python/app/tests/stores/test_call_flag_store.py"


def _check(source: str, path: str = TEST_PATH) -> list[Diagnostic]:
    return MockWithoutSpec().check(Path(path), source)


@illustrative_examples(MockWithoutSpec)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


_BARE_MOCK = """
from unittest import mock

def test_thing():
    client = mock.Mock()
    assert client is not None
"""


# Test-path gating: the rule ONLY fires inside test files.                     #


@pytest.mark.parametrize(
    "path",
    [
        "test_call_store.py",
        "call_store_test.py",
        "tests/conftest.py",
        "conftest.py",
        "python/app/tests/stores/seed.py",
        "deeply/nested/tests/data/factory.py",
    ],
)
def test_fires_in_test_paths(path: str):
    assert len(_check(_BARE_MOCK, path)) == 1


@pytest.mark.parametrize(
    "path",
    [
        "python/app/app/calls/call_store.py",
        "src/service.py",
        "a/testing/thing.py",
        "attestation.py",
    ],
)
def test_skips_non_test_paths(path: str):
    assert _check(_BARE_MOCK, path) == []


# Positive: every unspecced construction spelling fires.                       #


@pytest.mark.parametrize(
    "call",
    [
        "mock.Mock()",
        "mock.MagicMock()",
        "mock.AsyncMock()",
        "mock.NonCallableMock()",
        "mock.NonCallableMagicMock()",
        "mock.Mock(return_value=3)",
        "mock.AsyncMock(side_effect=ValueError)",
        "mock.patch('agent.main.thing')",
        "mock.patch.object(Service, 'run')",
    ],
)
def test_flags_unspecced_module_qualified_calls(call: str):
    src = f"""
from unittest import mock

def test_thing():
    double = {call}
    assert double
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "imported",
    ["Mock", "MagicMock", "AsyncMock", "NonCallableMock", "NonCallableMagicMock", "patch"],
)
def test_flags_direct_symbol_imports(imported: str):
    src = f"""
from unittest.mock import {imported}

def test_thing():
    double = {imported}()
    assert double
"""
    assert len(_check(src)) == 1


def test_flags_aliased_module_import():
    src = """
import unittest.mock as m

def test_thing():
    assert m.Mock()
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize("factory", ["Mock", "NonCallableMock", "NonCallableMagicMock"])
def test_flags_fully_qualified_mock(factory: str):
    src = f"""
import unittest.mock

def test_thing():
    assert unittest.mock.{factory}()
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize("factory", ["AsyncMock", "NonCallableMock", "NonCallableMagicMock"])
def test_flags_aliased_symbol_import(factory: str):
    src = f"""
from unittest.mock import {factory} as Fake

def test_thing():
    assert Fake()
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize("factory", ["NonCallableMock", "NonCallableMagicMock"])
def test_shadowed_non_callable_symbol_is_not_assumed_to_be_unittest_mock(factory: str):
    src = f"""
from unittest.mock import {factory}

def test_thing({factory}):
    assert {factory}()
"""
    assert _check(src) == []


@pytest.mark.parametrize("fixture", ["mocker", "class_mocker", "module_mocker", "package_mocker", "session_mocker"])
@pytest.mark.parametrize(
    "call", ["Mock()", "MagicMock()", "AsyncMock()", "patch('app.send')", "patch.object(App, 'send')"]
)
def test_flags_pytest_mock_fixture_constructors(fixture: str, call: str):
    src = f"""
def test_thing({fixture}):
    double = {fixture}.{call}
    assert double
"""
    assert len(_check(src)) == 1


def test_unrelated_object_named_mocker_is_not_assumed_to_be_pytest_mock():
    src = """
def test_thing(tool):
    tool.mocker.Mock()
    assert tool
"""
    assert _check(src) == []


def test_plain_helper_parameter_named_mocker_is_not_assumed_to_be_pytest_mock() -> None:
    src = """
def build_double(mocker):
    return mocker.Mock()

def test_thing(tool):
    assert build_double(tool)
"""

    assert _check(src) == []


def test_pytest_fixture_receiving_mocker_is_analyzed() -> None:
    src = """
import pytest

@pytest.fixture
def client(mocker):
    return mocker.Mock()
"""

    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "source",
    [
        """
from unittest.mock import Mock

def test_thing(Mock):
    double = Mock()
    assert double
""",
        """
from unittest import mock

def test_thing(mock):
    double = mock.Mock()
    assert double
""",
        """
import unittest.mock

def test_thing(unittest):
    double = unittest.mock.Mock()
    assert double
""",
    ],
)
def test_shadowed_import_binding_is_not_resolved_as_unittest_mock(source: str):
    assert _check(source) == []


def test_unrelated_local_shadow_does_not_hide_module_import() -> None:
    src = """
from unittest import mock
from unittest.mock import Mock

def helper(mock, Mock):
    return mock, Mock

def test_thing():
    mock.Mock().missing()
    Mock().missing()
"""

    assert len(_check(src)) == 2


def test_same_named_locals_in_other_tests_do_not_pollute_call_recorder_facts():
    src = """
from unittest import mock

def test_recorder():
    callback = mock.Mock()
    callback()
    callback.assert_called_once()

def test_collaborator():
    callback = mock.Mock()
    callback.domain_method()
"""
    [diag] = _check(src)
    assert diag.line == 10


# FP guard: a spec-bearing argument gives the double a real contract.          #


@pytest.mark.parametrize(
    "kwarg",
    [
        "spec=Room",
        "spec_set=Room",
        "wraps=real_object",
    ],
)
def test_spec_bearing_kwargs_are_exempt(kwarg: str):
    src = f"""
from unittest import mock

def test_thing():
    assert mock.Mock({kwarg})
"""
    assert _check(src) == []


@pytest.mark.parametrize("factory", ["Mock", "MagicMock", "AsyncMock", "NonCallableMock", "NonCallableMagicMock"])
@pytest.mark.parametrize("kwarg", ["autospec=True", "new=replacement", "new_callable=Factory"])
def test_patch_only_keywords_do_not_constrain_mock_constructors(factory: str, kwarg: str) -> None:
    src = f"""
from unittest import mock

def test_thing():
    double = mock.{factory}({kwarg})
    double.missing_collaborator_method()
"""

    assert len(_check(src)) == 1


def test_kwargs_forwarding_is_exempt():
    # `**overrides` may carry a spec; the call site no longer states its own
    # contract, so we decline to guess rather than emit a probable FP.
    src = """
from unittest import mock

def test_thing(overrides):
    assert mock.Mock(**overrides)
"""
    assert _check(src) == []


def test_spec_among_other_kwargs_is_exempt():
    src = """
from unittest import mock

def test_thing():
    assert mock.AsyncMock(spec=Store, return_value=7, name="s")
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "factory",
    ["mock.Mock", "mock.MagicMock", "mock.AsyncMock", "mock.NonCallableMock"],
)
def test_patch_new_callable_mock_subclass_still_requires_a_contract(factory: str) -> None:
    src = f"""
from unittest import mock

def test_thing():
    with mock.patch("app.send", new_callable={factory}) as send:
        send.domain_method()
"""

    assert len(_check(src)) == 1


def test_directly_imported_new_callable_async_mock_still_requires_a_contract() -> None:
    src = """
from unittest.mock import AsyncMock, patch

def test_thing():
    with patch("app.send", new_callable=AsyncMock) as send:
        send.domain_method()
"""

    assert len(_check(src)) == 1


@pytest.mark.parametrize("factory", ["StringIO", "ConcreteFake", "make_replacement"])
def test_unknown_new_callable_may_create_a_concrete_replacement(factory: str) -> None:
    src = f"""
from unittest.mock import patch

def test_thing():
    with patch("app.send", new_callable={factory}) as replacement:
        assert replacement
"""

    assert _check(src) == []


@pytest.mark.parametrize("create", ["True", "dynamic_create"])
def test_patch_of_a_possibly_missing_attribute_is_exempt(create: str) -> None:
    src = f"""
from unittest.mock import patch

def test_thing():
    with patch("app.future_hook", create={create}):
        pass
"""

    assert _check(src) == []


def test_patch_create_false_still_requires_a_contract() -> None:
    src = """
from unittest.mock import patch

def test_thing():
    with patch("app.send", create=False):
        pass
"""

    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "replacement",
    ["mock.DEFAULT", "DEFAULT", "DEFAULT_ALIAS"],
)
def test_patch_default_sentinel_still_generates_an_unrestricted_mock(replacement: str) -> None:
    imports = "from unittest import mock\nfrom unittest.mock import DEFAULT, DEFAULT as DEFAULT_ALIAS"
    src = f"""
{imports}

def test_thing():
    with mock.patch("app.send", new={replacement}):
        pass
"""

    assert len(_check(src)) == 1


def test_positional_patch_default_still_generates_an_unrestricted_mock() -> None:
    src = """
from unittest.mock import DEFAULT, patch

def test_thing():
    with patch("app.send", DEFAULT):
        pass
"""

    assert len(_check(src)) == 1


def test_new_callable_none_still_uses_the_default_mock_factory() -> None:
    src = """
from unittest.mock import patch

def test_thing():
    with patch("app.send", new_callable=None):
        pass
"""

    assert len(_check(src)) == 1


# FP guard: `spec` / `new` are POSITIONAL parameters of these signatures, and  # that is how they are nearly always spelled.


@pytest.mark.parametrize(
    ("exempt", "flagged"),
    [
        # `Mock(spec=None, wraps=None, ...)` — arg 1 is `spec`.
        ("mock.Mock(Room)", "mock.Mock()"),
        ("mock.MagicMock(Room)", "mock.MagicMock()"),
        ("mock.AsyncMock(Room)", "mock.AsyncMock()"),
        ("mock.NonCallableMock(Room)", "mock.NonCallableMock()"),
        ("mock.NonCallableMagicMock(Room)", "mock.NonCallableMagicMock()"),
        # `patch(target, new=DEFAULT, ...)` — arg 2 is `new`.
        ("mock.patch('agent.main.run', fake_run)", "mock.patch('agent.main.run')"),
        # `patch.object(target, attribute, new=DEFAULT, ...)` — arg 3 is `new`.
        (
            "mock.patch.object(Service, 'run', fake_run)",
            "mock.patch.object(Service, 'run')",
        ),
    ],
)
def test_positional_replacement_is_exempt_but_its_absence_is_flagged(exempt: str, flagged: str):
    template = """
from unittest import mock

def test_thing():
    assert {call}
"""
    assert _check(template.format(call=exempt)) == []
    assert len(_check(template.format(call=flagged))) == 1


def test_star_args_forwarding_is_exempt():
    # `*args` may carry the positional `new`; the arity is unknown, so decline
    # to guess rather than emit a probable FP — the `**kwargs` policy, mirrored.
    src = """
from unittest import mock

def test_thing(args):
    assert mock.patch(*args)
"""
    assert _check(src) == []


@pytest.mark.parametrize("kwarg", ["spec=None", "spec_set=None", "autospec=False", "autospec=None"])
def test_disabled_or_empty_contract_keywords_remain_unspecced(kwarg: str):
    src = f"""
from unittest.mock import NonCallableMock

def test_thing():
    double = NonCallableMock({kwarg})
    assert double.some_attribute
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize("option", ["spec=False", "spec_set=False"])
@pytest.mark.parametrize(
    "factory", ["mock.patch('module.Client', {option})", "mock.patch.object(owner, 'Client', {option})"]
)
@pytest.mark.parametrize("decorator", [False, True])
def test_disabled_patch_specs_do_not_supply_a_contract(option: str, factory: str, decorator: bool) -> None:
    call = factory.format(option=option)
    body = (
        f"@{call}\ndef test_client(client):\n    assert client\n"
        if decorator
        else f"def test_client():\n    with {call} as client:\n        assert client\n"
    )
    assert len(_check("from unittest import mock\n" + body)) == 1


@pytest.mark.parametrize(
    "call",
    [
        "mock.Mock(spec=False)",
        "mock.Mock(spec_set=False)",
        "mock.patch('module.Client', spec=False, autospec=True)",
        "mock.patch('module.Client', spec=False, spec_set=Contract)",
        "mock.patch('module.Client', spec_set=False, new=fake)",
    ],
)
def test_disabled_patch_spec_fix_preserves_other_contracts(call: str) -> None:
    source = f"from unittest import mock\ndef test_client():\n    client = {call}\n    assert client.some_attribute\n"
    assert _check(source) == []


def test_decorator_form_with_a_positional_replacement_is_exempt():
    src = """
from unittest.mock import patch

@patch("black.dump_to_file", dump_to_stderr)
def test_thing(self):
    assert True
"""
    assert _check(src) == []


# FP guard: a double that is only called and introspected is a stub function / #
# call recorder — there is no collaborator type for `spec=` to name.           #


def test_call_recorder_is_exempt():
    src = """
from unittest import mock

def test_thing():
    validate_stub = mock.MagicMock()
    validate_stub('A', 'pre')
    validate_stub.assert_called_once_with('A', 'pre')
    validate_stub.reset_mock()
    assert validate_stub.call_args_list
"""
    assert _check(src) == []


def test_recorder_that_is_never_called_is_still_flagged():
    src = """
from unittest import mock

def test_thing():
    dbsession = mock.MagicMock()
    assert dbsession is not None
"""
    assert len(_check(src)) == 1


def test_recorder_read_back_through_a_domain_attribute_is_still_flagged():
    src = """
from unittest import mock

def test_thing():
    session = mock.MagicMock()
    session('ping')
    session.close()
"""
    assert len(_check(src)) == 1


def test_called_recorder_handed_to_production_is_still_flagged():
    src = """
from unittest import mock

def test_thing():
    callback = mock.MagicMock()
    callback('probe')
    run(callback)
    callback.assert_called_once_with('probe')
"""
    assert len(_check(src)) == 1


def test_call_recorder_introspection_passed_to_assertion_helper_is_exempt():
    src = """
from unittest import mock

def test_thing():
    callback = mock.MagicMock()
    callback('probe')
    assert_equal(callback.call_count, 1)
"""
    assert _check(src) == []


# FP guard: an `except ImportError` stand-in has nothing importable to spec.   #


@pytest.mark.parametrize("caught", ["ImportError", "ModuleNotFoundError", "(ImportError, OSError)"])
def test_import_failure_stand_in_is_exempt(caught: str):
    src = f"""
from unittest import mock

try:
    import uvloop
except {caught}:
    uvloop = mock.Mock()
"""
    assert _check(src) == []


def test_stand_in_for_a_non_import_failure_is_still_flagged():
    src = """
from unittest import mock

try:
    backend = load_backend()
except ValueError:
    backend = mock.Mock()
"""
    assert len(_check(src)) == 1


def test_mock_outside_the_import_handler_is_still_flagged():
    src = """
from unittest import mock

try:
    import uvloop
except ImportError:
    uvloop = mock.Mock()

def test_thing():
    assert mock.Mock()
"""
    assert len(_check(src)) == 1


# FP guard: `sys.modules[...]` values are import-loader stubs. There is no    #
# importable collaborator to use as their spec.                               #


def test_sys_modules_import_stub_is_exempt():
    src = """
import sys
from unittest.mock import MagicMock

sys.modules["optional_sdk"] = MagicMock()
"""
    assert _check(src) == []


def test_generated_test_is_ignored() -> None:
    assert _check(f"# generated by protoc\n{_BARE_MOCK}") == []


@pytest.mark.parametrize(
    "target",
    [
        'registry.modules["optional_sdk"]',
        "sys.modules",
        'system.modules["optional_sdk"]',
    ],
)
def test_only_exact_imported_sys_modules_subscript_is_exempt(target: str):
    src = f"""
import sys
import sys as system
from unittest.mock import MagicMock

{target} = MagicMock()
"""
    assert len(_check(src)) == 1


def test_shadowed_sys_modules_target_is_still_flagged():
    src = """
import sys
from unittest.mock import MagicMock

def test_thing(sys):
    sys.modules["optional_sdk"] = MagicMock()
"""
    assert len(_check(src)) == 1


# FP guard: an untouched dependency placeholder used once to construct the   #
# subject under test cannot silently accept a production attribute access.    #


def test_inert_imported_constructor_placeholder_is_exempt():
    src = """
from unittest.mock import AsyncMock
from app.client import GenericAuthClient

def test_header_helper():
    auth_store = AsyncMock()
    client = GenericAuthClient(auth_store=auth_store, base_url="https://example.test")
    assert client.header_value() == "value"
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "extra_use",
    [
        "    auth_store.fetch.return_value = 1",
        "    auth_store()",
        "    auth_store.assert_not_called()",
        "    assert auth_store is not None",
        "    consume(auth_store)",
    ],
)
def test_constructor_placeholder_with_any_other_use_is_still_flagged(extra_use: str):
    src = f"""
from unittest.mock import AsyncMock
from app.client import GenericAuthClient

def test_client():
    auth_store = AsyncMock()
    client = GenericAuthClient(auth_store=auth_store)
{extra_use}
    assert client
"""
    assert len(_check(src)) == 1


def test_mock_add_spec_before_domain_use_constrains_the_double() -> None:
    src = """
from unittest.mock import Mock

def test_client():
    client = Mock()
    client.mock_add_spec(Client, spec_set=True)
    client.send()
"""

    assert _check(src) == []


def test_mock_add_spec_after_domain_use_does_not_hide_the_unspecced_access() -> None:
    src = """
from unittest.mock import Mock

def test_client():
    client = Mock()
    client.send()
    client.mock_add_spec(Client, spec_set=True)
"""

    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "construction",
    [
        "client = make_client(auth_store)",
        "client = GenericAuthClient([auth_store])",
        "GenericAuthClient(auth_store)",
        "client = GenericAuthClient(auth_store, auth_store)",
    ],
)
def test_only_one_direct_argument_of_an_assigned_imported_constructor_is_exempt(construction: str):
    src = f"""
from unittest.mock import AsyncMock
from app.client import GenericAuthClient, make_client

def test_client():
    auth_store = AsyncMock()
    {construction}
"""
    assert len(_check(src)) == 1


# FP guard: the name is only trusted when a unittest.mock import backs it.     #
# This is what keeps hand-rolled MockFoo/Mock doubles out of the results.      #


def test_locally_defined_mock_class_is_not_flagged():
    src = """
class Mock:
    def __init__(self) -> None:
        self.calls = []

def test_thing():
    assert Mock()
"""
    assert _check(src) == []


def test_hand_rolled_fake_implementing_an_abc_is_not_flagged():
    src = """
from agent.ports import PaymentGatewayClient

class MockPaymentGatewayClient(PaymentGatewayClient):
    async def fetch(self, key: str) -> str:
        return "canned"

def test_thing():
    assert MockPaymentGatewayClient()
"""
    assert _check(src) == []


def test_unrelated_module_named_mock_is_not_flagged():
    src = """
from myapp import mock

def test_thing():
    assert mock.Mock()
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "expr",
    [
        "mock.ANY",
        "mock.sentinel.thing",
        "mock.call(1, 2)",
        "mock.create_autospec(Service)",
    ],
)
def test_non_construction_mock_helpers_are_not_flagged(expr: str):
    src = f"""
from unittest import mock

def test_thing():
    assert {expr}
"""
    assert _check(src) == []


def test_bare_reference_without_call_is_not_flagged():
    src = """
from unittest import mock

def test_thing(double: mock.Mock):
    assert isinstance(double, mock.Mock)
"""
    assert _check(src) == []


def test_patch_object_on_a_non_patcher_receiver_is_not_flagged():
    src = """
from unittest import mock

def test_thing():
    assert registry.object("name")
"""
    assert _check(src) == []


# FP guard: `receiver.method = Mock(...)` is a canned stub for one callable,   #
# not an unspecced collaborator — the contract belongs to the receiver.        #


@pytest.mark.parametrize(
    "stub",
    [
        "mock.Mock(return_value=1)",
        "mock.AsyncMock(return_value=1)",
        "mock.MagicMock(side_effect=ValueError)",
    ],
)
def test_canned_method_stub_on_an_attribute_is_exempt(stub: str):
    # `Mock(spec=X)` children are not awaitable, so a *correctly* specced double
    # must stub its async methods this way to be usable at all.
    src = f"""
from unittest import mock

def test_thing():
    store = mock.Mock(spec=Store)
    store.get = {stub}
    run(store)
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "evidence",
    [
        "    store.get.assert_awaited_once_with('id')",
        "    assert store.get.call_count == 1",
        "    store.get('id')",
    ],
)
def test_attribute_stub_proved_callable_by_use_is_exempt(evidence: str):
    src = f"""
from unittest import mock

def test_thing():
    store = mock.Mock(spec=Store)
    store.get = mock.AsyncMock()
    run(store)
{evidence}
"""
    assert _check(src) == []


def test_attribute_double_with_no_callable_evidence_is_still_flagged():
    # Absence of attribute reads is not evidence of callability.
    src = """
from unittest import mock

def test_thing():
    room = mock.Mock(spec=Room)
    room.local_participant = mock.Mock()
    run(room)
"""
    assert len(_check(src)) == 1


def test_attribute_double_read_back_through_a_domain_attribute_is_still_flagged():
    # A namespace double: the file walks it, so `spec=` has a real referent.
    src = """
from unittest import mock

def test_thing():
    api = mock.Mock(spec=LiveKitAPI)
    api.room = mock.Mock(return_value=1)
    api.room.delete_room("r")
"""
    assert len(_check(src)) == 1


def test_every_namespace_level_of_a_walked_chain_is_still_flagged():
    # `ctx.api` and `ctx.api.sip` are namespace doubles; only the leaf stub goes.
    src = """
from unittest import mock

def test_thing():
    ctx = mock.Mock(spec=JobContext)
    ctx.api = mock.Mock()
    ctx.api.sip = mock.Mock()
    ctx.api.sip.create_sip_participant = mock.AsyncMock(return_value=1)
    run(ctx)
"""
    assert len(_check(src)) == 2


@pytest.mark.parametrize(
    "target",
    ["rooms[0].get", "make_room().get", "room.get = other.get"],
)
def test_stub_on_a_non_dotted_target_is_still_flagged(target: str):
    # Two occurrences of `rooms[0]` need not denote the same object, and a chained assignment binds the one double to
    # several places at once, so neither can be reasoned about by path.
    src = f"""
from unittest import mock

def test_thing(rooms, other):
    {target} = mock.AsyncMock(return_value=1)
"""
    assert len(_check(src)) == 1


def test_collaborator_shapes_still_fire_alongside_the_stub_guard():
    # The shapes the rule exists for, in one file, so a future widening of the attribute guard breaks here: a bare bound
    # double, a constructor kwarg, a `patch` context manager, and a `monkeypatch.setattr` replacement.
    src = """
from unittest import mock

def test_thing(monkeypatch):
    session = mock.AsyncMock()
    service = Service(store=mock.Mock())
    monkeypatch.setattr(module, "fetch", mock.AsyncMock(return_value=1))
    with mock.patch("module.send"):
        run(session, service)
"""
    assert len(_check(src)) == 4


# Edge cases: empty / syntax error / multiple hits / position / sort order.    #


@pytest.mark.parametrize("source", ["", "   \n\n  ", "# just a comment\n"])
def test_empty_source_is_clean(source: str):
    assert _check(source) == []


def test_syntax_error_returns_no_diagnostics():
    assert _check("def test_x(:\n    mock.Mock()\n") == []


def test_multiple_hits_in_one_file():
    src = """
from unittest import mock

def test_one():
    assert mock.Mock()

def test_two():
    assert mock.AsyncMock()
    assert mock.MagicMock(spec=Thing)
    assert mock.patch("x.y")
"""
    assert len(_check(src)) == 3


def test_reports_line_and_column_of_the_call():
    src = """
from unittest import mock

def test_thing():
    double = mock.Mock()
"""
    [diag] = _check(src)
    assert (diag.line, diag.col) == (5, 14)
    assert diag.code == "SARJ040"


def test_diagnostics_are_sorted_by_position():
    src = """
from unittest import mock

def test_thing():
    a = mock.Mock()
    b = mock.AsyncMock()
    c = mock.MagicMock()
"""
    diags = _check(src)
    assert [d.line for d in diags] == sorted(d.line for d in diags)


def test_message_names_the_offending_symbol():
    src = """
from unittest import mock

def test_thing():
    assert mock.patch.object(Service, "run")
"""
    [diag] = _check(src)
    assert "`patch.object`" in diag.message


def test_file_without_any_mock_import_is_skipped_entirely():
    src = """
def test_thing():
    assert Mock()
    assert patch("a.b")
"""
    assert _check(src) == []


_DEFAULT_PATCH_MESSAGE = (
    "`patch` generates an unrestricted replacement. Use `autospec=True` or `spec=True`, or pass a "
    "concrete `new=` replacement."
)
_DEFAULT_PATCH_OBJECT_MESSAGE = (
    "`patch.object` generates an unrestricted replacement. Use `autospec=True` or `spec=True`, or pass a "
    "concrete `new=` replacement."
)


def test_patch_with_new_callable_advises_spec_or_replacing_new_callable(subtests: pytest.Subtests) -> None:
    cases = (
        ('patch("asyncio.sleep", new_callable=AsyncMock)', "patch"),
        ('patch("asyncio.sleep", new_callable=MagicMock)', "patch"),
        ('patch("asyncio.sleep", new_callable=Mock)', "patch"),
        ('patch("asyncio.sleep", new_callable=AsyncMock, return_value=None)', "patch"),
        ('patch.object(Service, "run", new_callable=AsyncMock)', "patch.object"),
        ('mocker.patch("asyncio.sleep", new_callable=AsyncMock)', "patch"),
        ('mocker.patch.object(Service, "run", new_callable=MagicMock)', "patch.object"),
    )
    for call, expected_label in cases:
        with subtests.test(call=call):
            src = f"""
from unittest.mock import AsyncMock, MagicMock, Mock, patch

def test_pause(mocker):
    with {call}:
        pass
"""
            [diag] = _check(src)
            assert diag.message == (
                f"`{expected_label}` with `new_callable=` generates an unrestricted replacement. Add `spec=True` or "
                "`spec_set=True`, replace `new_callable=` with `autospec=True` (when the target itself is the right "
                "callable type), or pass a concrete `new=` replacement instead of mock kwargs."
            )


def test_patch_with_new_callable_none_keeps_default_message() -> None:
    src = """
from unittest.mock import patch

def test_pause():
    with patch("asyncio.sleep", new_callable=None):
        pass
"""
    [diag] = _check(src)
    assert diag.message == _DEFAULT_PATCH_MESSAGE


def test_class_patch_with_callable_side_effect_warns_against_autospec_self_binding(
    subtests: pytest.Subtests,
) -> None:
    cases = (
        ('patch.object(Reader, "read", side_effect=_respond)', "patch.object"),
        ('patch.object(mod.Reader, "read", side_effect=_respond)', "patch.object"),
        ('patch.object(target=Reader, attribute="read", side_effect=_respond)', "patch.object"),
        ('patch.object(type(reader), "read", side_effect=_respond)', "patch.object"),
        ('patch.object(reader.__class__, "read", side_effect=_respond)', "patch.object"),
        ('patch.object(Reader, "read", side_effect=lambda index: index + 1)', "patch.object"),
        ('patch.object(Reader, "read", side_effect=helper.respond)', "patch.object"),
        ('patch.object(Reader, "read", side_effect=make_responder())', "patch.object"),
        ('patch("httpx.HTTPTransport.handle_request", side_effect=respond)', "patch"),
        ('patch(target="httpx.HTTPTransport.handle_request", side_effect=respond)', "patch"),
        ('patch(f"{_MOD}.Reader.read", side_effect=_respond)', "patch"),
        ('patch(_MOD + ".Reader.read", side_effect=_respond)', "patch"),
        ('mocker.patch.object(Reader, "read", side_effect=_respond)', "patch.object"),
        ('mocker.patch("httpx.HTTPTransport.handle_request", side_effect=respond)', "patch"),
    )
    for call, expected_label in cases:
        with subtests.test(call=call):
            src = f"""
from unittest.mock import patch

def test_read(mocker, reader):
    with {call}:
        pass
"""
            [diag] = _check(src)
            assert diag.message == (
                f"`{expected_label}` on a class with `side_effect=` generates an unrestricted replacement. Use "
                "`autospec=True` (updating `side_effect` to accept `self` for instance methods), use `spec=True` for "
                "instance methods without `assert_*_with`, or replace `side_effect=` with a `new=` callable matching "
                "the class binding."
            )


def test_class_patch_with_both_new_callable_and_callable_side_effect_gives_combined_advice() -> None:
    src = """
from unittest.mock import AsyncMock, patch

def test_read():
    with patch.object(Reader, "read", new_callable=AsyncMock, side_effect=_respond):
        pass
"""
    [diag] = _check(src)
    assert diag.message == (
        "`patch.object` on a class with `new_callable=` and `side_effect=` generates an unrestricted replacement. "
        "Add `spec=True` or `spec_set=True` (without `assert_*_with` on instance methods), replace `new_callable=` "
        "with `autospec=True` (updating `side_effect` to accept `self` for instance methods), or pass a `new=` "
        "replacement matching the class binding instead of mock kwargs."
    )


def test_non_class_or_non_callable_side_effect_patches_keep_default_message(subtests: pytest.Subtests) -> None:
    cases = (
        ('patch.object(reader, "read", side_effect=_respond)', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(self.reader, "read", side_effect=_respond)', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader(), "read", side_effect=_respond)', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader, "read")', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader, "read", return_value=1)', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader, "read", side_effect=None)', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader, "read", side_effect=[1, 2])', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader, "read", side_effect=(1, 2))', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader, "read", side_effect={1, 2})', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader, "read", side_effect={"a": 1})', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader, "read", side_effect=iter([1, 2]))', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader, "read", side_effect=AssertionError("boom"))', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader, "read", side_effect=httpx.ConnectError("boom"))', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader, "read", side_effect=ValueError)', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch.object(Reader, "read", side_effect=StopIteration)', _DEFAULT_PATCH_OBJECT_MESSAGE),
        ('patch("pkg.module.func", side_effect=_respond)', _DEFAULT_PATCH_MESSAGE),
        ('patch("pkg.module.Reader", side_effect=make_reader)', _DEFAULT_PATCH_MESSAGE),
        ('patch("PIL.open", side_effect=_respond)', _DEFAULT_PATCH_MESSAGE),
        ('patch("IPython.embed", side_effect=_respond)', _DEFAULT_PATCH_MESSAGE),
        ('patch("Reader", side_effect=_respond)', _DEFAULT_PATCH_MESSAGE),
        ('patch("Reader.", side_effect=_respond)', _DEFAULT_PATCH_MESSAGE),
        ('patch(f"{_MOD}.module.func", side_effect=_respond)', _DEFAULT_PATCH_MESSAGE),
        ('patch(f"{_MOD}Something.read", side_effect=_respond)', _DEFAULT_PATCH_MESSAGE),
        ('patch(_MOD + ".module.func", side_effect=_respond)', _DEFAULT_PATCH_MESSAGE),
        ('patch(_MOD + "Something.read", side_effect=_respond)', _DEFAULT_PATCH_MESSAGE),
        ('patch("httpx.HTTPTransport.handle_request")', _DEFAULT_PATCH_MESSAGE),
        (
            'patch("httpx.HTTPTransport.handle_request", side_effect=AssertionError("No real HTTP transport."))',
            _DEFAULT_PATCH_MESSAGE,
        ),
    )
    for call, expected_message in cases:
        with subtests.test(call=call):
            src = f"""
from unittest.mock import patch

def test_read(self, reader):
    with {call}:
        pass
"""
            [diag] = _check(src)
            assert diag.message == expected_message
