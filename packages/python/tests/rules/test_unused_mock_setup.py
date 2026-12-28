from pathlib import Path
import subprocess
import sys
import textwrap
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules.unused_mock_setup import UnusedMockSetup


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


TEST_PATH = "python/app/tests/unit/test_billing.py"


def _check(source: str, path: str = TEST_PATH) -> list[Diagnostic]:
    return UnusedMockSetup().check(Path(path), textwrap.dedent(source))


_PUBLIC_EXAMPLES = UnusedMockSetup.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(UnusedMockSetup().check(Path(example.focus_path), example.focus_source)) == example.expected_count


_OVERWRITTEN = """
from unittest.mock import Mock

def test_charge():
    charge = Mock()
    gateway = Mock(charge=charge)
    other_mock = Mock()
    charge.return_value = 1
    charge.return_value = 2
    assert billing.charge(gateway) == 2
"""

_ASSERTED_NOT_CALLED = """
from unittest.mock import Mock

def test_no_bearer_skips_lookup():
    lookup = Mock()
    lookup.return_value = None
    client.get("/mcp/test")
    lookup.assert_not_called()
"""


# Path gating.                                                                 #


@pytest.mark.parametrize("path", ["test_x.py", "x_test.py", "a/tests/y.py", "conftest.py"])
def test_fires_in_test_paths(path: str):
    assert len(_check(_OVERWRITTEN, path)) == 1


@pytest.mark.parametrize("path", ["src/service.py", "a/testing/thing.py", "billing.py"])
def test_skips_non_test_paths(path: str):
    assert _check(_OVERWRITTEN, path) == []


# Shape A: the configuration is overwritten before anything can read it.       #


def test_flags_adjacent_overwrite():
    assert len(_check(_OVERWRITTEN)) == 1


@pytest.mark.parametrize(
    "action",
    [
        "import order\n    fetch.return_value = 2",
        "from order import amount; fetch.return_value = 2",
        "import order\n    fetch.configure_mock(return_value=2)",
        "import order\n    fetch.assert_not_called()",
        "fetch.assert_not_called()\n    import order",
        "with patch('order.watch'):\n        pass\n    fetch.assert_not_called()",
        "patch('order.watch').start()\n    fetch.assert_not_called()",
        "pending.start()\n    fetch.assert_not_called()",
        "TestCase().enterContext(pending)\n    fetch.assert_not_called()",
        "OrderCase.enterClassContext(patch('order.watch'))\n    fetch.assert_not_called()",
        "with pending:\n        pass\n    fetch.assert_not_called()",
        "with patch.dict('order.watch', {}):\n        pass\n    fetch.assert_not_called()",
        "with patch.multiple('order', watch=2):\n        pass\n    fetch.assert_not_called()",
    ],
)
def test_import_can_observe_a_patch_without_calling_it(tmp_path: Path, action: str) -> None:
    (tmp_path / "target.py").write_text("fetch = None\n")
    (tmp_path / "order.py").write_text(
        "import target\namount = target.fetch.return_value\nassert amount == 1\nwatch = {}\n"
    )
    source = (
        "from unittest import TestCase\n"
        "class OrderCase(TestCase): pass\n"
        "from unittest.mock import patch\n"
        "@patch('target.fetch')\n"
        "def test_order(fetch):\n"
        "    pending = patch('order.watch')\n"
        "    fetch.return_value = 1\n"
        f"    {action}\n"
        "test_order()\n"
    )
    [diagnostic] = _check(source)
    fixed = fix_source(Path(TEST_PATH), source, rule_ids=[UnusedMockSetup.id])
    path = tmp_path / "test_order.py"
    path.write_text(fixed)
    result = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode == 0, result.stderr
    assert fixed == source
    assert diagnostic.message in diagnostic.format()
    assert "no fix" in diagnostic.format()
    assert "import" in diagnostic.format()
    assert "no fix" not in diagnostic.message
    assert "__dict__" not in type(diagnostic).__dict__


def test_import_can_call_a_published_mock_before_overwrite(tmp_path: Path) -> None:
    (tmp_path / "target.py").write_text("fetch = None\n")
    (tmp_path / "order.py").write_text("import target\namount = target.fetch()\n")
    source = (
        "import target\n"
        "from unittest.mock import Mock\n"
        "def test_order():\n"
        "    gateway = Mock()\n"
        "    target.fetch = gateway\n"
        "    gateway.return_value = 1\n"
        "    import order\n"
        "    gateway.return_value = 2\n"
        "    assert order.amount == 1\n"
        "    assert gateway() == 2\n"
        "test_order()\n"
    )
    [diagnostic] = _check(source)
    fixed = fix_source(Path(TEST_PATH), source, rule_ids=[UnusedMockSetup.id])
    path = tmp_path / "test_order.py"
    path.write_text(fixed)
    result = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode == 0, result.stderr
    assert fixed == source
    assert "no fix" in diagnostic.format()


@pytest.mark.parametrize(
    ("header", "prefix", "call"),
    [
        ("from importlib import reload\nimport order\n", "", "reload(order)"),
        ("import importlib\nimport order\n", "", "importlib.reload(order)"),
        ("from importlib import reload as reimport\nimport order\n", "", "reimport(order)"),
        ("import importlib\nimport order\n", "    reimport = importlib.reload\n", "reimport(order)"),
        ("import pkgutil\n", "", "pkgutil.resolve_name('order:watch')"),
        ("import runpy\n", "", "runpy.run_module('order')"),
        ("import pydoc\n", "", "pydoc.locate('order.watch')"),
        ("import pytest\n", "", "pytest.importorskip('order')"),
        ("def load_order():\n    import order\n", "", "load_order()"),
        ("", "    def load():\n        import order\n", "load()"),
        ("", "    pending = patch('order.watch')\n    activate = lambda: pending.start()\n", "activate()"),
        ("", "    pending = patch('order.watch')\n    start = pending.start\n", "start()"),
        ("", "", "patch('order.watch')(lambda _: None)()"),
        ("", "", "@patch('order.watch')\n    def inner(_): pass\n    inner()"),
        ("", "", "@patch.dict('order.watch', {})\n    def inner(): pass\n    inner()"),
    ],
)
def test_reload_helpers_aliases_and_dynamic_imports_keep_never_called_setup(
    tmp_path: Path, header: str, prefix: str, call: str
) -> None:
    (tmp_path / "target.py").write_text("fetch = None\n")
    (tmp_path / "order.py").write_text(
        "import target\nwatch = {}\nif target.fetch is not None:\n    assert target.fetch.return_value == 1\n"
    )
    source = (
        f"{header}"
        "from unittest.mock import patch\n"
        "@patch('target.fetch')\n"
        "def test_order(fetch):\n"
        f"{prefix}"
        "    fetch.return_value = 1\n"
        f"    {call}\n"
        "    fetch.assert_not_called()\n"
        "test_order()\n"
    )
    assert len(_check(source)) == 1
    fixed = fix_source(Path(TEST_PATH), source, rule_ids=[UnusedMockSetup.id])
    path = tmp_path / "test_order.py"
    path.write_text(fixed)
    result = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode == 0, result.stderr
    assert fixed == source


def test_async_context_exec_module_and_mocker_alias_keep_never_called_setup(subtests: pytest.Subtests) -> None:
    for name, source in [
        (
            "mocker-alias",
            (
                "from unittest.mock import patch\n"
                "@patch('target.fetch')\n"
                "def test_order(fetch, mocker):\n"
                "    mp = mocker.patch\n"
                "    fetch.return_value = 1\n"
                "    mp('order.watch')\n"
                "    fetch.assert_not_called()\n"
            ),
        ),
        (
            "exec-module",
            (
                "from unittest.mock import patch\n"
                "@patch('target.fetch')\n"
                "def test_order(fetch, loader, mod):\n"
                "    fetch.return_value = 1\n"
                "    loader.exec_module(mod)\n"
                "    fetch.assert_not_called()\n"
            ),
        ),
        (
            "enter-async-context",
            (
                "from unittest.mock import patch\n"
                "@patch('target.fetch')\n"
                "async def test_order(fetch, stack, cm):\n"
                "    fetch.return_value = 1\n"
                "    await stack.enter_async_context(cm)\n"
                "    fetch.assert_not_called()\n"
            ),
        ),
        (
            "enter-async-context-unittest",
            (
                "from unittest.mock import patch\n"
                "@patch('target.fetch')\n"
                "async def test_order(fetch, case, cm):\n"
                "    fetch.return_value = 1\n"
                "    await case.enterAsyncContext(cm)\n"
                "    fetch.assert_not_called()\n"
            ),
        ),
        (
            "aenter",
            (
                "from unittest.mock import patch\n"
                "@patch('target.fetch')\n"
                "async def test_order(fetch, cm):\n"
                "    fetch.return_value = 1\n"
                "    await cm.__aenter__()\n"
                "    fetch.assert_not_called()\n"
            ),
        ),
    ]:
        with subtests.test(case=name):
            assert len(_check(source)) == 1
            assert fix_source(Path(TEST_PATH), source, rule_ids=[UnusedMockSetup.id]) == source


def test_safe_controls_remain_autofixable(subtests: pytest.Subtests) -> None:
    for name, source in [
        (
            "local-mock-pytest-raises",
            (
                "from unittest.mock import Mock\n"
                "import pytest\n"
                "def test_local_mock_with_pytest_raises():\n"
                "    sender = Mock()\n"
                "    sender.return_value = 1\n"
                "    with pytest.raises(ValueError):\n"
                "        validate('')\n"
                "    sender.assert_not_called()\n"
            ),
        ),
        (
            "local-mock-with-import",
            (
                "from unittest.mock import Mock\n"
                "def test_local_mock_with_import():\n"
                "    sender = Mock()\n"
                "    sender.return_value = 1\n"
                "    import json\n"
                "    _ = json\n"
                "    sender.assert_not_called()\n"
            ),
        ),
        (
            "patch-decorator-adjacent-overwrite",
            (
                "from unittest.mock import patch\n"
                "@patch('target.fetch')\n"
                "def test_patch_adjacent_overwrite(fetch):\n"
                "    fetch.return_value = 1\n"
                "    fetch.return_value = 2\n"
                "    assert fetch() == 2\n"
            ),
        ),
        (
            "with-patch-adjacent-overwrite",
            (
                "from unittest.mock import patch\n"
                "def test_with_patch_adjacent_overwrite():\n"
                "    with patch('target.fetch') as fetch:\n"
                "        fetch.return_value = 1\n"
                "        fetch.return_value = 2\n"
                "        assert fetch() == 2\n"
            ),
        ),
        (
            "mocker-patch-constructor-adjacent-overwrite",
            (
                "def test_mocker_patch_adjacent_overwrite(mocker):\n"
                "    fetch = mocker.patch('target.fetch', return_value=1)\n"
                "    fetch.return_value = 2\n"
                "    assert fetch() == 2\n"
            ),
        ),
    ]:
        with subtests.test(case=name):
            assert len(_check(source)) == 1
            fixed = fix_source(Path(TEST_PATH), source, rule_ids=[UnusedMockSetup.id])
            assert fixed != source
            assert "return_value=1" not in fixed
            assert "return_value = 1" not in fixed
            assert fix_source(Path(TEST_PATH), fixed, rule_ids=[UnusedMockSetup.id]) == fixed


def test_patched_never_called_setup_with_exit_stack_and_alias_stays_review_only(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    (tmp_path / "target.py").write_text("fetch = None\n")
    (tmp_path / "order.py").write_text("import target\nwatch = {}\nassert target.fetch.return_value == 1\n")
    for name, source in [
        (
            "exit-stack-callback",
            (
                "from contextlib import ExitStack\n"
                "from unittest.mock import patch\n"
                "def load_order():\n"
                "    import order\n"
                "@patch('target.fetch')\n"
                "def test_order(fetch):\n"
                "    with ExitStack() as stack:\n"
                "        stack.callback(load_order)\n"
                "        fetch.return_value = 1\n"
                "    fetch.assert_not_called()\n"
                "test_order()\n"
            ),
        ),
        (
            "aliased-patch",
            (
                "from unittest.mock import patch as mock_patch\n"
                "@mock_patch('target.fetch')\n"
                "def test_order(fetch):\n"
                "    fetch.return_value = 1\n"
                "    with mock_patch('order.watch'):\n"
                "        pass\n"
                "    fetch.assert_not_called()\n"
                "test_order()\n"
            ),
        ),
    ]:
        with subtests.test(case=name):
            [diag] = _check(source)
            fixed = fix_source(Path(TEST_PATH), source, rule_ids=[UnusedMockSetup.id])
            path = tmp_path / "test_order.py"
            path.write_text(fixed)
            result = subprocess.run(
                [sys.executable, str(path)], capture_output=True, text=True, timeout=10, check=False
            )
            assert result.returncode == 0, result.stderr
            assert fixed == source
            assert "no fix" in diag.format()


def test_safe_overwrite_in_with_block_is_fixed_beside_import_sensitive_setup() -> None:
    source = (
        "from unittest.mock import patch\n"
        "def test_order():\n"
        "    with patch('target.fetch') as fetch:\n"
        "        fetch.return_value = 1\n"
        "        fetch.return_value = 2\n"
        "        import order\n"
        "    fetch.assert_not_called()\n"
    )
    assert len(_check(source)) == 2
    fixed = fix_source(Path(TEST_PATH), source, rule_ids=[UnusedMockSetup.id])
    assert fixed == source.replace("        fetch.return_value = 1\n", "")
    assert fix_source(Path(TEST_PATH), fixed, rule_ids=[UnusedMockSetup.id]) == fixed


@pytest.mark.parametrize("observer", ["import order", "watch = mocker.patch('order.watch', return_value=4)"])
def test_import_keeps_patch_keyword_but_allows_a_later_dead_write(observer: str) -> None:
    source = (
        "def test_order(mocker):\n"
        "    fetch = mocker.patch('target.fetch', return_value=1)\n"
        f"    {observer}\n"
        "    fetch.return_value = 2\n"
        "    fetch.return_value = 3\n"
        "    assert fetch() == 3\n"
        "    import unrelated\n"
    )
    assert len(_check(source)) == 2
    fixed = fix_source(Path(TEST_PATH), source, rule_ids=[UnusedMockSetup.id])
    assert fixed == source.replace("    fetch.return_value = 2\n", "")
    assert fix_source(Path(TEST_PATH), fixed, rule_ids=[UnusedMockSetup.id]) == fixed


@pytest.mark.parametrize("patch", ["dict('order.watch', {})", "multiple('order', watch=2)"])
def test_mocker_patch_can_import_a_module_before_a_never_called_assertion(patch: str) -> None:
    source = (
        "from unittest.mock import patch\n"
        "@patch('target.fetch')\n"
        "def test_order(fetch, mocker):\n"
        "    fetch.return_value = 1\n"
        f"    mocker.patch.{patch}\n"
        "    fetch.assert_not_called()\n"
    )
    assert len(_check(source)) == 1
    assert fix_source(Path(TEST_PATH), source, rule_ids=[UnusedMockSetup.id]) == source


@pytest.mark.parametrize("target", ["pending", "self.pending"])
def test_patcher_activation_does_not_require_a_unique_factory_binding(target: str) -> None:
    source = (
        "from unittest.mock import patch\n"
        "import unittest.mock as mock\n"
        "def helper(factory=patch): pass\n"
        "class TestOrder:\n"
        "    @mock.patch('target.fetch')\n"
        "    def test_order(self, fetch):\n"
        f"        {target} = patch('order.watch')\n"
        "        fetch.return_value = 1\n"
        f"        {target}.start()\n"
        f"        {target} = None\n"
        "        fetch.assert_not_called()\n"
    )
    assert len(_check(source)) == 1
    assert fix_source(Path(TEST_PATH), source, rule_ids=[UnusedMockSetup.id]) == source


def test_flags_overwritten_side_effect():
    src = """
from unittest.mock import Mock

def test_charge():
    charge = Mock()
    gateway = Mock(charge=charge)
    charge.side_effect = ValueError
    charge.side_effect = TypeError
    billing.charge(gateway)
"""
    assert len(_check(src)) == 1


def test_flags_overwrite_of_a_deep_path():
    src = """
from unittest.mock import Mock

def test_set():
    get = Mock()
    self.backend = Mock(one_client=Mock(kv=Mock(get=get)))
    get.return_value = (1, {})
    get.return_value = (2, {})
    assert self.backend.get("k")
"""
    assert len(_check(src)) == 1


def test_flags_immediately_overwritten_pytest_mock_patch_keyword():
    src = """
def test_cli(mocker, session):
    prompt_session = mocker.patch("app.cli.PromptSession", return_value=None)
    prompt_session.return_value = 2
    run_cli()
"""
    [diag] = _check(src)
    assert (diag.line, diag.col) == (3, 5)
    assert "`prompt_session.return_value`" in diag.message
    assert "retaining the mock constructor and binding" in diag.message


def test_flags_immediately_overwritten_imported_mock_constructor_keyword():
    src = """
from unittest.mock import Mock

def test_charge():
    gateway = Mock(return_value=1)
    gateway.return_value = 2
    assert charge(gateway) == 2
"""
    assert len(_check(src)) == 1


def test_tracks_independent_constructor_configurations_until_a_use():
    src = """
from unittest.mock import Mock

def test_charge():
    gateway = Mock(return_value=1)
    logger = Mock(return_value="message")
    gateway.return_value = 2
    assert charge(gateway, logger) == 2
"""
    assert len(_check(src)) == 1


_HASHING_KEY = (
    "events = []\nclass Key:\n    def __hash__(self):\n        events.append('hash')\n        return 1\nkey = Key()\n"
)
_SETTER_TARGET = "events = []\nclass Target:\n    @property\n    def side_effect(self):\n        return None\n    @side_effect.setter\n    def side_effect(self, value):\n        events.append(value)\n"
_ITERATING_VALUES = (
    "events = []\nclass Values:\n    def __iter__(self):\n        events.append('iterate')\n        return iter((1,))\n"
)


@pytest.mark.parametrize("terminal_assertion", [False, True])
@pytest.mark.parametrize(
    ("setup", "value", "attribute", "observation", "error", "removable"),
    [
        pytest.param("", "1", "return_value", "", None, True, id="inert-scalar"),
        pytest.param("value = 1\n", "value", "return_value", "", None, True, id="initialized-scalar"),
        pytest.param(
            "events = []\ndef seed():\n    events.append('seed')\n    return 1\n",
            "seed()",
            "return_value",
            "assert events == ['seed']\n",
            None,
            False,
            id="rhs-effect",
        ),
        pytest.param(
            "def seed():\n    raise ValueError('seed')\n",
            "seed()",
            "return_value",
            "",
            "ValueError: seed",
            False,
            id="rhs-error",
        ),
        pytest.param("", "missing", "return_value", "", "NameError", False, id="uninitialized-name"),
        pytest.param(_HASHING_KEY, "{key}", "return_value", "assert events == ['hash']\n", None, False, id="set-hash"),
        pytest.param(
            _HASHING_KEY, "{key: 1}", "return_value", "assert events == ['hash']\n", None, False, id="dict-hash"
        ),
        pytest.param(
            f"{_ITERATING_VALUES}values = Values()\n",
            "values",
            "side_effect",
            "assert events == ['iterate']\n",
            None,
            False,
            id="native-setter-iteration",
        ),
        pytest.param(
            f"import builtins\n{_ITERATING_VALUES}builtins.ValueError = Values()\n",
            "ValueError",
            "side_effect",
            "assert events == ['iterate']\n",
            None,
            False,
            id="mutated-builtin-exception",
        ),
        pytest.param(
            f"{_ITERATING_VALUES}__import__('builtins').ValueError = Values()\n",
            "ValueError",
            "side_effect",
            "assert events == ['iterate']\n",
            None,
            False,
            id="dynamic-builtin-namespace",
        ),
        pytest.param(
            "events = []\nnative = Mock.__setattr__\ndef configure(self, name, value):\n    if name == 'side_effect' and value == 1:\n        events.append('set')\n    native(self, name, value)\nMock.__setattr__ = configure\n",
            "1",
            "side_effect",
            "assert events == ['set']\n",
            None,
            False,
            id="mutated-native-constructor",
        ),
        pytest.param(
            _SETTER_TARGET,
            "1",
            "return_value.side_effect",
            "assert events == [1, 2]\n",
            None,
            False,
            id="configured-custom-receiver",
        ),
        pytest.param(
            _SETTER_TARGET,
            "1",
            "child.side_effect",
            "assert events == [1, 2]\n",
            None,
            False,
            id="assigned-custom-receiver",
        ),
    ],
)
def test_removable_operation_preserves_native_effects(
    tmp_path: Path,
    *,
    setup: str,
    value: str,
    attribute: str,
    observation: str,
    error: str | None,
    removable: bool,
    terminal_assertion: bool,
) -> None:
    assignment = f"    mock.{attribute} = {value}\n"
    factory = "Mock(return_value=Target())" if attribute == "return_value.side_effect" else "Mock()"
    receiver = "mock.child = Target()\n" if attribute == "child.side_effect" else ""
    finish = (
        "mock.assert_not_called()\n"
        if terminal_assertion
        else (
            ("mock.side_effect = None\n" if attribute == "side_effect" else "")
            + "mock.return_value = 2\nassert mock() == 2\n"
        )
    )
    if "." in attribute:
        finish = "mock.assert_not_called()\n" if terminal_assertion else f"mock.{attribute} = 2\n"
        observation = "assert events == [1]\n" if terminal_assertion else observation
    source = (
        "from unittest.mock import Mock\n\ndef test_configuration():\n"
        + textwrap.indent(f"{setup}mock = {factory}\n{receiver}", "    ")
        + assignment
        + textwrap.indent(finish + observation, "    ")
        + "\ntest_configuration()\n"
    )
    assert bool(_check(source)) is removable
    for index, program in enumerate((source, source.replace(assignment, ""))):
        path = tmp_path / f"configuration_{index}.py"
        path.write_text(
            "import builtins\nsaved = builtins.ValueError\ntry:\n"
            + textwrap.indent(program, "    ")
            + "finally:\n    builtins.ValueError = saved\n"
        )
        result = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=10, check=False)
        expected_error = error if index == 0 else "AssertionError" if not removable and error is None else None
        if expected_error is None:
            assert result.returncode == 0, result.stderr
        else:
            assert result.returncode == 1
            assert expected_error in result.stderr


def test_constructor_remediation_keeps_the_native_mock_binding(tmp_path: Path) -> None:
    source = "from unittest.mock import Mock\ndef test_charge():\n    gateway = Mock(return_value=1)\n    gateway.return_value = 2\n    assert gateway() == 2\ntest_charge()\n"
    [diagnostic] = _check(source)
    assert "Remove the overwritten constructor keyword" in diagnostic.message
    path = tmp_path / "configuration.py"
    path.write_text(source.replace("Mock(return_value=1)", "Mock()"))
    result = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "source",
    [
        "def test_charge(value):\n    mock = Mock()\n    mock.side_effect = value\n    mock.side_effect = None\n",
        "def test_charge(ValueError):\n    mock = Mock()\n    mock.side_effect = ValueError\n    mock.side_effect = None\n",
        "def test_charge():\n    mock = Mock(return_value=missing)\n    mock.return_value = 2\n",
        "def test_charge():\n    mock = Mock()\n    mock.return_value = {[1]: 2}\n    mock.return_value = 2\n",
        "def test_charge():\n    mock.return_value = 1\n    mock = Mock()\n    mock.return_value = 2\n",
        "def test_charge(enabled):\n    if enabled:\n        mock = Mock()\n    mock.return_value = 1\n    mock.return_value = 2\n",
    ],
)
def test_unresolved_or_non_native_values_are_not_removable(source: str) -> None:
    assert _check(f"from unittest.mock import Mock\n{source}") == []


@pytest.mark.parametrize(
    "prefix", ["import builtins as native\n", "from builtins import ValueError\n", "namespace = __builtins__\n"]
)
def test_explicit_builtin_namespace_access_excludes_native_assumptions(prefix: str) -> None:
    assert _check(prefix + _OVERWRITTEN) == []


@pytest.mark.parametrize(
    "factory",
    [
        "mocker.patch('app.target', new=Target())",
        "mocker.patch('app.target', Target())",
        "mocker.patch('app.target', new_callable=Target)",
        "mocker.patch(*arguments)",
        "mocker.patch.object(Holder, 'target', new=Target())",
        "mocker.patch.object(Holder, 'target', Target())",
        "mocker.patch.object(Holder, 'target', **options)",
        "mocker.patch.object(Holder, *arguments)",
        "mocker.Mock(_mock_delegate=Target())",
    ],
)
def test_patch_replacement_options_do_not_prove_a_native_receiver(factory: str) -> None:
    source = (
        f"def test_configuration(mocker):\n    mock = {factory}\n    mock.side_effect = 1\n    mock.side_effect = 2\n"
    )
    assert _check(source) == []


def test_dotted_assignment_can_substitute_a_custom_receiver(tmp_path: Path) -> None:
    assignment = "    holder.child.side_effect = 1\n"
    source = (
        f"from unittest.mock import Mock\n{_SETTER_TARGET}"
        "class Holder:\n    def __setattr__(self, name, value):\n        object.__setattr__(self, name, Target())\n"
        "def test_configuration():\n    holder = Holder()\n    holder.child = Mock()\n"
        f"{assignment}    holder.child.side_effect = 2\n    assert events == [1, 2]\n"
        "test_configuration()\n"
    )
    assert _check(source) == []
    for index, program in enumerate((source, source.replace(assignment, ""))):
        path = tmp_path / f"receiver_{index}.py"
        path.write_text(program)
        result = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=10, check=False)
        assert result.returncode == index, result.stderr
        if index:
            assert "AssertionError" in result.stderr


@pytest.mark.parametrize(
    ("before", "after", "entry"),
    [
        ("observe(mock)\n", "", "test_configuration()"),
        ("alias = mock\nobserve(alias)\n", "", "test_configuration()"),
        ("", "return mock\n", "observe(test_configuration())"),
    ],
    ids=("passed", "aliased", "returned"),
)
def test_escaped_receiver_can_observe_configuration_without_calling(
    tmp_path: Path, before: str, after: str, entry: str
) -> None:
    assignment = "    mock.return_value = 1\n"
    body = textwrap.indent(f"{before}mock.assert_not_called()\n{after}", "    ")
    source = (
        "from unittest.mock import Mock\nevents = []\n"
        "def observe(value):\n    if value.return_value == 1:\n        events.append(1)\n"
        f"def test_configuration():\n    mock = Mock()\n{assignment}{body}{entry}\nassert events == [1]\n"
    )
    assert _check(source) == []
    for index, program in enumerate((source, source.replace(assignment, ""))):
        path = tmp_path / f"observer_{index}.py"
        path.write_text(program)
        result = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=10, check=False)
        assert result.returncode == index, result.stderr
        if index:
            assert "AssertionError" in result.stderr


def test_effectful_call_after_mock_construction_can_observe_initial_configuration():
    src = """
def test_cli(mocker, session):
    prompt_session = mocker.patch("app.cli.PromptSession", return_value=session)
    run_cli()
    prompt_session.return_value = replacement
"""
    assert _check(src) == []


def test_unproven_mock_like_constructor_is_not_assumed_to_be_a_mock():
    src = """
def test_charge():
    gateway = Mock(return_value=first)
    gateway.return_value = second
    assert charge(gateway) == second
"""
    assert _check(src) == []


def test_flags_three_writes_as_two_findings():
    src = """
from unittest.mock import Mock

def test_charge():
    charge = Mock()
    gateway = Mock(charge=charge)
    charge.return_value = 1
    charge.return_value = 2
    charge.return_value = 3
    assert billing.charge(gateway) == 3
"""
    assert len(_check(src)) == 2


def test_message_names_the_overwriting_line():
    [diag] = _check(_OVERWRITTEN)
    assert "overwritten on line 9" in diag.message
    assert "`charge.return_value`" in diag.message


def test_reports_the_first_of_the_pair():
    [diag] = _check(_OVERWRITTEN)
    assert (diag.line, diag.col) == (8, 5)
    assert diag.code == "SARJ067"


@pytest.mark.parametrize(
    "filler",
    [
        pytest.param("expected = 7", id="literal-assign"),
        pytest.param("expected = [1, 2, {'a': 'b'}]", id="literal-collection"),
        pytest.param("pass", id="pass"),
        pytest.param("import json", id="import"),
        pytest.param('"a note about the mock"', id="string-expression"),
        pytest.param("other_mock.return_value = 1", id="other-mock-config"),
    ],
)
def test_inert_statements_between_the_writes_still_flag(filler: str):
    src = f"""
from unittest.mock import Mock

def test_charge():
    charge = Mock()
    gateway = Mock(charge=charge)
    other_mock = Mock()
    charge.return_value = 1
    {filler}
    charge.return_value = 2
    assert billing.charge(gateway) == 2
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "filler",
    [
        pytest.param("billing.charge(gateway)", id="call"),
        pytest.param("result = billing.charge(gateway)", id="call-in-assignment"),
        pytest.param("value = config.timeout", id="attribute-load-may-be-a-property"),
        pytest.param("value = rows[0]", id="subscript-may-be-getitem"),
        pytest.param("config.timeout = 3", id="attribute-store-may-be-a-setter"),
        pytest.param("rows[0] = 3", id="subscript-store-may-be-setitem"),
        pytest.param("del charge", id="del"),
        pytest.param("return None", id="return"),
        pytest.param("assert charge() == 1", id="assert-that-calls"),
    ],
)
def test_effectful_statement_between_the_writes_is_exempt(filler: str):
    src = f"""
def test_charge():
    charge.return_value = 1
    {filler}
    charge.return_value = 2
    assert billing.charge(gateway) == 2
"""
    assert _check(src) == []


def test_await_between_the_writes_is_exempt():
    src = """
async def test_charge():
    charge.return_value = 1
    await billing.charge(gateway)
    charge.return_value = 2
    assert await billing.charge(gateway) == 2
"""
    assert _check(src) == []


def test_nested_def_between_the_writes_is_exempt():
    # celery's `raise_on_second_call` closure reassigns `setuid.side_effect`
    # and is *called* later, so the pair is not dead.
    src = """
def test_with_uid():
    def raise_on_second_call(*args):
        setuid.side_effect = OSError()

    setuid.side_effect = raise_on_second_call
    maybe_drop_privileges(uid="user")
"""
    assert _check(src) == []


def test_a_write_inside_a_nested_def_does_not_pair_with_one_outside():
    src = """
def test_with_uid():
    setuid.side_effect = first
    def bump(*args):
        setuid.side_effect = OSError()
    maybe_drop_privileges(uid="user")
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "nested",
    [
        pytest.param("if flag:\n        charge.return_value = 2", id="if"),
        pytest.param("with patch('x'):\n        charge.return_value = 2", id="with"),
        pytest.param("for _ in range(2):\n        charge.return_value = 2", id="for"),
        pytest.param("try:\n        charge.return_value = 2\n    except OSError:\n        pass", id="try"),
    ],
)
def test_a_write_in_a_nested_block_does_not_pair_with_the_outer_one(nested: str):
    src = f"""
def test_charge():
    charge.return_value = 1
    {nested}
    assert billing.charge(gateway)
"""
    assert _check(src) == []


def test_two_writes_inside_the_same_nested_block_still_flag():
    src = """
from unittest.mock import Mock

def test_charge():
    charge = Mock()
    gateway = Mock(charge=charge)
    if flag:
        charge.return_value = 1
        charge.return_value = 2
    assert billing.charge(gateway)
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param("charge.return_value = 1", "charge.side_effect = ValueError", id="return-then-side-effect"),
        pytest.param("charge.side_effect = None", "charge.return_value = 1", id="side-effect-cleared-then-return"),
        pytest.param("charge.return_value = 1", "gateway.refund.return_value = 2", id="different-attribute"),
        pytest.param("alpha.charge.return_value = 1", "beta.charge.return_value = 2", id="different-mock"),
        pytest.param(
            "charge.return_value = 1",
            "charge.return_value.ok = True",
            id="mutating-the-configured-value",
        ),
    ],
)
def test_writes_to_different_targets_are_exempt(first: str, second: str):
    src = f"""
def test_charge():
    {first}
    {second}
    assert billing.charge(gateway)
"""
    assert _check(src) == []


# Shape B: the test asserts the configured path was never called.              #


def test_flags_configuration_contradicted_by_assert_not_called():
    assert len(_check(_ASSERTED_NOT_CALLED)) == 1


def test_flags_assert_not_awaited():
    src = """
from unittest.mock import AsyncMock

async def test_skips_lookup():
    lookup = AsyncMock()
    lookup.return_value = None
    await handle(request)
    lookup.assert_not_awaited()
"""
    assert len(_check(src)) == 1


def test_parent_negative_assertion_does_not_prove_child_configuration_dead():
    src = """
from unittest.mock import Mock

def test_skips_fetch():
    client = Mock()
    client.get.return_value.json.return_value = {"a": 1}
    service.run()
    client.get.assert_not_called()
"""
    assert _check(src) == []


def test_flags_side_effect_configuration_too():
    src = """
from unittest.mock import Mock

def test_skips_lookup():
    lookup = Mock()
    lookup.side_effect = [1, 2]
    handle(request)
    lookup.assert_not_called()
"""
    assert len(_check(src)) == 1


def test_flags_inside_a_test_method():
    src = """
from unittest.mock import Mock

class TestIndex:
    def test_conflict_leaves_update_alone(self):
        update = Mock()
        x = Mock()
        update.return_value = {"result": "updated"}
        x._set_with_state(task_id, result, state)
        update.assert_not_called()
"""
    assert len(_check(src)) == 1


def test_trailing_plain_assertions_do_not_rescue_the_setup():
    src = """
from unittest.mock import Mock

def test_skips_lookup():
    lookup = Mock()
    lookup.return_value = None
    handle(request)
    lookup.assert_not_called()
    assert sink.entries[0].auth_method == "none"
"""
    assert len(_check(src)) == 1


def test_trailing_assertion_call_on_another_mock_does_not_rescue_the_setup():
    src = """
from unittest.mock import Mock

def test_skips_lookup():
    lookup = Mock()
    audit = Mock()
    audit.record = Mock()
    lookup.return_value = None
    handle(request)
    lookup.assert_not_called()
    audit.record.assert_called_once_with("none")
"""
    assert len(_check(src)) == 1


def test_trailing_mock_assertion_with_an_effectful_argument_rescues_the_setup():
    src = """
def test_skips_lookup():
    lookup.return_value = None
    handle(request)
    lookup.assert_not_called()
    audit.record.assert_called_once_with(build_expected_record())
"""
    assert _check(src) == []


def test_message_names_the_asserted_path():
    [diag] = _check(_ASSERTED_NOT_CALLED)
    assert "`lookup`" in diag.message
    assert "never" in diag.message


def test_the_exact_assert_not_called_message():
    [diag] = _check(_ASSERTED_NOT_CALLED)
    assert diag.message == (
        "`lookup.return_value` is configured here, but the test ends by proving "
        "`lookup` was never called, so its behavior cannot affect the test. "
        "Delete this inert configuration; retain the mock constructor and binding"
    )


def test_the_act_on_the_assertions_own_line_still_precedes_it():
    # Boundary on `last_effect <= line`: the last thing that can drive the mock shares a line with the assertion, so it still ran *before* it and nothing follows.
    src = """
from unittest.mock import Mock

def test_skips_lookup():
    lookup = Mock()
    lookup.return_value = None
    handle(request); lookup.assert_not_called()
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "positive",
    [
        pytest.param("lookup.assert_called_once()", id="assert_called_once"),
        pytest.param("lookup.assert_called_with(1)", id="assert_called_with"),
        pytest.param("lookup.assert_awaited_once()", id="assert_awaited_once"),
        pytest.param("lookup.assert_has_calls([call(1)])", id="assert_has_calls"),
        pytest.param("lookup.assert_any_call(1)", id="assert_any_call"),
        pytest.param("assert lookup.call_count == 2", id="call_count"),
        pytest.param("assert lookup.called", id="called"),
        pytest.param("assert lookup.call_args.args == (1,)", id="call_args"),
        pytest.param("assert lookup.await_count == 1", id="await_count"),
        pytest.param("lookup.reset_mock()", id="reset_mock"),
        pytest.param("assert service.assert_called_once", id="positive-on-the-base-mock"),
        pytest.param("lookup.inner.assert_called_once()", id="positive-on-an-extension"),
    ],
)
def test_a_positive_call_assertion_anywhere_exempts_the_setup(positive: str):
    # `pool_close.assert_not_awaited()` then `await shutdown()` then `pool_close.assert_awaited_once()` is a mid-test
    # checkpoint; the setup fires two lines later.
    src = f"""
def test_lookup_is_deferred():
    lookup.return_value = None
    handle(request)
    lookup.assert_not_called()
    {positive}
"""
    assert _check(src) == []


def test_a_positive_call_assertion_in_a_nested_helper_exempts_the_setup():
    src = """
def test_lookup_is_deferred():
    lookup.return_value = None
    handle(request)
    lookup.assert_not_called()

    def verify_later():
        lookup.assert_called_once()
"""
    assert _check(src) == []


def test_a_positive_assertion_on_a_sibling_path_does_not_exempt():
    # `x._server.get` being called says nothing about `update`.
    src = """
from unittest.mock import Mock

def test_conflict():
    update = Mock()
    x = Mock()
    update.return_value = {"result": "updated"}
    x._set_with_state(task_id, result, state)
    assert x._server.get.call_count == 1
    x._server.index.assert_called_once_with(id=task_id)
    update.assert_not_called()
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "tail",
    [
        pytest.param("handle(other_request)", id="second-act"),
        pytest.param("result = handle(other_request)", id="second-act-with-result"),
        pytest.param("assert handle(other_request) is None", id="second-act-inside-assert"),
        pytest.param("lookup.return_value = 2\n    handle(other_request)", id="reconfigured-then-second-act"),
    ],
)
def test_code_after_the_assertion_that_can_run_the_mock_is_exempt(tail: str):
    src = f"""
def test_lookup():
    lookup.return_value = None
    handle(request)
    lookup.assert_not_called()
    {tail}
    assert True
"""
    assert _check(src) == []


def test_reconfiguring_after_the_assertion_without_a_second_act_still_flags():
    # Nothing runs after either write, so both the assertion and the rewrite
    # confirm the first value was never observed.
    src = """
from unittest.mock import Mock

def test_lookup():
    lookup = Mock()
    lookup.return_value = None
    handle(request)
    lookup.assert_not_called()
    lookup.return_value = 2
    assert True
"""
    assert len(_check(src)) == 1


def test_an_await_after_the_assertion_is_exempt():
    src = """
async def test_lookup():
    lookup.return_value = None
    await handle(request)
    lookup.assert_not_called()
    await shutdown()
"""
    assert _check(src) == []


def test_assertion_before_the_configuration_is_exempt():
    # An assertion before setup does not consume the later configured mock.
    src = """
def test_lookup():
    lookup.assert_not_called()
    lookup.return_value = None
    assert True
"""
    assert _check(src) == []


def test_a_configuration_on_the_assertions_own_line_is_still_for_what_comes_next():
    # Boundary on `line > stmt.lineno`: same line, configuration second.
    src = """
def test_lookup():
    lookup.assert_not_called(); lookup.return_value = None
    assert True
"""
    assert _check(src) == []


def test_configuration_then_assertion_on_the_same_line_is_exempt():
    src = """
def test_lookup():
    lookup.return_value = None; lookup.assert_not_called()
"""
    assert _check(src) == []


def test_assert_not_called_on_an_unrelated_path_is_exempt():
    src = """
def test_lookup():
    lookup.return_value = None
    handle(request)
    audit.record.assert_not_called()
"""
    assert _check(src) == []


def test_assert_not_called_on_an_extension_of_the_configured_path_is_exempt():
    # `lookup.inner` never being called says nothing about whether
    # `lookup` itself returned the configured value.
    src = """
def test_lookup():
    lookup.return_value = None
    handle(request)
    lookup.inner.assert_not_called()
"""
    assert _check(src) == []


def test_assert_not_called_in_a_nested_helper_does_not_reach_the_outer_setup():
    src = """
def test_lookup():
    lookup.return_value = None

    def _later():
        lookup.assert_not_called()

    register(_later)
"""
    assert _check(src) == []


def test_a_nested_helpers_configuration_does_not_pair_with_the_outer_assertion():
    # The mirror of the case above, and the one that pins `_NESTED_SCOPES`: a nested `def` owns its own scope, so the rule refuses to pair across the boundary in either direction.
    src = """
def test_lookup():
    def _arrange():
        lookup.return_value = None

    _arrange()
    handle(request)
    lookup.assert_not_called()
"""
    assert _check(src) == []


# Proven no-match boundaries.                                                  #


def test_reading_the_configured_value_between_writes_observes_the_first_setup():
    src = """
from unittest.mock import Mock

def test_lookup():
    lookup = Mock()
    lookup.return_value = first
    observed = lookup.return_value
    lookup.return_value = second
    assert observed is first
"""
    assert _check(src) == []


def test_a_mock_constructor_keyword_can_observe_another_pending_mock():
    src = """
from unittest.mock import Mock

def test_lookup():
    service = Mock(return_value=first)
    wrapper = Mock(return_value=service())
    service.return_value = second
    assert wrapper() is first
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    ("configuration", "observation", "replacement"),
    [
        pytest.param(
            "value.__add__.return_value = 7",
            "observed = value + 1",
            "value.__add__.return_value = 8",
            id="addition",
        ),
        pytest.param(
            "value.__eq__.return_value = True",
            "observed = value == sentinel",
            "value.__eq__.return_value = False",
            id="equality",
        ),
        pytest.param(
            "value.__iter__.return_value = iter(items)",
            "observed = [*value]",
            "value.__iter__.return_value = iter(())",
            id="iteration",
        ),
        pytest.param(
            "value.__format__.return_value = 'shown'",
            "observed = f'{value}'",
            "value.__format__.return_value = 'replaced'",
            id="formatting",
        ),
    ],
)
def test_magic_method_execution_observes_the_configured_value(
    configuration: str,
    observation: str,
    replacement: str,
):
    src = f"""
from unittest.mock import MagicMock

def test_protocol(items, sentinel):
    value = MagicMock()
    {configuration}
    {observation}
    {replacement}
    assert observed is not None
"""
    assert _check(src) == []


def test_directly_asserting_the_return_value_observes_the_setup():
    src = """
from unittest.mock import Mock

def test_lookup():
    lookup = Mock()
    lookup.return_value = result
    assert lookup.return_value is result
    lookup.assert_not_called()
"""
    assert _check(src) == []


def test_mutually_exclusive_configuration_and_negative_assertion_do_not_pair():
    src = """
from unittest.mock import Mock

def test_lookup(enabled):
    lookup = Mock()
    if enabled:
        lookup.return_value = result
    else:
        lookup.assert_not_called()
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    ("path", "banner"),
    [
        pytest.param("tests/generated/test_client.py", "", id="generated-directory"),
        pytest.param(
            TEST_PATH,
            "# Code generated by the API compiler. DO NOT EDIT.\n",
            id="generated-banner",
        ),
    ],
)
def test_generated_tests_are_excluded(path: str, banner: str):
    source = """
from unittest.mock import Mock

def test_charge():
    charge = Mock()
    gateway = Mock(charge=charge)
    charge.return_value = 1
    charge.return_value = 2
    assert billing.charge(gateway) == 2
"""
    assert _check(banner + source, path) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
events = []

class Configuration:
    @property
    def return_value(self):
        return None

    @return_value.setter
    def return_value(self, value):
        events.append(value)

def test_configuration():
    config = Configuration()
    config.return_value = first
    config.return_value = second
    assert events == [first, second]
""",
            id="ordinary-property-setter",
        ),
        pytest.param(
            """
def test_configuration():
    config.return_value = result
    exercise(config)
    config.assert_not_called()
""",
            id="custom-negative-assert-api",
        ),
    ],
)
def test_unproven_mock_like_apis_are_excluded(source: str):
    assert _check(source) == []


def test_rebound_mocker_parameter_is_not_treated_as_the_pytest_mock_fixture():
    src = """
def test_lookup(mocker):
    mocker = custom_factory
    service = mocker.patch("app.service", return_value=first)
    service.return_value = second
    assert service() is second
"""
    assert _check(src) == []


def test_unknown_assert_method_after_negative_assertion_can_observe_the_setup():
    src = """
from unittest.mock import Mock

def test_lookup():
    lookup = Mock()
    lookup.return_value = result
    exercise(service)
    lookup.assert_not_called()
    verifier.assert_consistent(service)
"""
    assert _check(src) == []


def test_returning_the_mock_after_a_negative_assertion_escapes_its_configuration():
    src = """
from unittest.mock import Mock

def configured_service():
    lookup = Mock()
    lookup.return_value = result
    exercise(service)
    lookup.assert_not_called()
    return service
"""
    assert _check(src) == []


def test_a_loop_backedge_does_not_make_the_previous_iteration_setup_dead():
    src = """
from unittest.mock import Mock

def test_lookup(results):
    lookup = Mock()
    for result in results:
        lookup.return_value = result
    assert lookup.return_value is results[-1]
"""
    assert _check(src) == []


def test_parent_not_called_does_not_prove_a_configured_child_was_unused():
    src = """
from unittest.mock import Mock

def test_lookup():
    lookup = Mock()
    lookup.return_value = result
    exercise(lookup)
    service.assert_not_called()
"""
    assert _check(src) == []


# Shapes the rule deliberately cannot see — documented in the docstring.       #


def test_a_configured_path_never_mentioned_again_is_not_flagged():
    # The dominant real-world shape and the reason shape 1 was dropped: the SUT
    # is handed the whole mock and picks `.refund` off it.
    src = """
def test_charge():
    gateway = MagicMock()
    charge.return_value = Receipt(ok=True)
    gateway.refund.return_value = Receipt(ok=True)
    result = billing.charge(gateway, 100)
    assert result.ok
"""
    assert _check(src) == []


def test_a_patch_bound_mock_configured_and_never_mentioned_is_not_flagged():
    src = """
def test_never_cache_headers():
    with mock.patch("time.time") as mocked_time:
        mocked_time.return_value = 1167616461.0
        response = never_cache(view)(request)
    assert response.headers["Expires"] == "Thu, 01 Jan 1970 00:00:00 GMT"
"""
    assert _check(src) == []


def test_an_entirely_unused_mock_is_left_to_ruff_f841():
    src = """
def test_charge():
    gateway = MagicMock()
    assert billing.charge(real_gateway, 100).ok
"""
    assert _check(src) == []


def test_configure_mock_keys_are_not_flagged():
    src = """
def test_charge():
    gateway.configure_mock(**{"refund.return_value": Receipt(ok=True)})
    assert billing.charge(gateway, 100).ok
"""
    assert _check(src) == []


def test_attach_mock_configuration_is_not_flagged():
    src = """
def test_charge():
    gateway.attach_mock(refund, "refund")
    assert billing.charge(gateway, 100).ok
"""
    assert _check(src) == []


def test_mock_constructor_configuration_is_not_flagged():
    src = """
def test_charge():
    gateway = Mock(**{"refund.return_value": Receipt(ok=True)})
    assert billing.charge(gateway, 100).ok
"""
    assert _check(src) == []


def test_a_fixture_configuring_a_mock_for_its_caller_is_not_flagged():
    src = """
@pytest.fixture
def gateway():
    mock_gateway = MagicMock()
    mock_charge.return_value = Receipt(ok=True)
    return mock_gateway
"""
    assert _check(src) == []


def test_setup_method_configuring_a_shared_mock_is_not_flagged():
    src = """
class TestBilling:
    def setup_method(self):
        self.gateway = MagicMock()
        self.charge.return_value = Receipt(ok=True)

    def test_charge(self):
        assert billing.charge(self.gateway, 100).ok
"""
    assert _check(src) == []


def test_module_level_configuration_is_not_flagged():
    src = """
charge.return_value = 1
charge.return_value = 2
"""
    assert _check(src) == []


# Edge cases.                                                                  #


@pytest.mark.parametrize("source", ["", "  \n\n ", "# comment\n"])
def test_empty_source_is_clean(source: str):
    assert _check(source) == []


def test_syntax_error_returns_no_diagnostics():
    assert _check("def test_x(:\n    a.return_value = 1\n") == []


def test_a_config_target_not_rooted_in_a_name_is_ignored():
    src = """
def test_charge():
    make_gateway().charge.return_value = 1
    make_gateway().charge.return_value = 2
    assert billing.charge(gateway)
"""
    assert _check(src) == []


def test_chained_assignment_is_ignored():
    src = """
def test_charge():
    charge.return_value = gateway.refund.return_value = 1
    charge.return_value = 2
    assert billing.charge(gateway)
"""
    assert _check(src) == []


def test_a_statement_dead_under_both_shapes_is_reported_once():
    src = """
from unittest.mock import Mock

def test_lookup():
    lookup = Mock()
    lookup.return_value = 1
    lookup.return_value = 2
    handle(request)
    lookup.assert_not_called()
"""
    assert len(_check(src)) == 2


def test_multiple_hits_in_one_file_are_sorted_by_position():
    src = """
from unittest.mock import Mock

def test_one():
    a = Mock()
    m = Mock(a=a)
    a.return_value = 1
    a.return_value = 2
    run(m)

def test_two():
    assert run(m)

def test_three():
    b = Mock()
    m = Mock(b=b)
    b.return_value = 1
    b.return_value = 2
    run(m)
"""
    diags = _check(src)
    assert [d.line for d in diags] == [7, 17]


def test_diagnostics_carry_the_rule_code():
    assert {d.code for d in _check(_ASSERTED_NOT_CALLED)} == {"SARJ067"}


def test_the_exact_overwrite_message():
    [diag] = _check(_OVERWRITTEN)
    assert diag.message == (
        "`charge.return_value` is set here and overwritten on line 9 with nothing in between "
        "that could call the mock, so this value is never used. Delete the dead setup, or move the code "
        "under test between the two configurations"
    )


def test_reports_the_position_of_a_finding_nested_in_a_class_and_a_with_block():
    src = """
from unittest.mock import Mock, patch

class TestBilling:
    def test_charge(self):
        charge = Mock()
        gateway = Mock(charge=charge)
        with patch("billing.clock"):
            charge.return_value = 1
            charge.return_value = 2
            assert billing.charge(gateway) == 2
"""
    [diag] = _check(src)
    assert (diag.line, diag.col) == (9, 13)


@pytest.mark.parametrize(
    "source",
    [
        "def test_values():\n    value = 1\n    return value\n",
        "from unittest.mock import Mock as Factory\ndef test_values():\n    value: object = None\n",
        "import unittest.mock as doubles\ndef test_values(mocker: object):\n    value = None\n",
        ("import pytest\n@pytest.mark.slow\ndef test_values(double):\n    double.return_value = 1\n"),
        (
            "def outer():\n    async def test_values(mocker):\n        value = 0\n"
            "        for item in items:\n            value = provider()\n"
        ),
        (
            "class TestValues:\n    def test_values(self, mocker):\n"
            "        if enabled:\n            value = mocker.Mock()\n"
        ),
    ],
    ids=("plain", "import-alias", "annotated-fixture", "patch-decorator", "nested-async", "conditional"),
)
def test_absent_direct_constructor_assignment_keeps_provenance_lazy(source: str) -> None:
    context = PythonFileContext(Path(TEST_PATH), source)
    assert UnusedMockSetup().check_context(context) == []
    assert "resource_provenance" not in vars(context)
    assert "binding_inventory" not in vars(context)


@pytest.mark.parametrize(
    ("prefix", "opening", "indent", "constructor", "annotation"),
    [
        ("from unittest.mock import Mock\n", "def test_value():\n", "    ", "Mock()", ""),
        ("import unittest.mock\n", "async def test_value():\n", "    ", "unittest.mock.Mock()", ""),
        (
            "import unittest.mock as doubles\n",
            "class TestValue:\n    def test_value(self):\n",
            "        ",
            "doubles.Mock()",
            "",
        ),
        (
            "from unittest.mock import AsyncMock as Factory\n",
            "def outer():\n    async def test_value():\n",
            "        ",
            "Factory()",
            ": object",
        ),
        (
            "from unittest.mock import Mock, patch\n",
            "@patch('app.clock')\ndef test_value(clock):\n",
            "    ",
            "Mock()",
            "",
        ),
        ("", "def test_value(mocker: object):\n", "    ", "mocker.Mock()", ""),
        ("", "def test_value(*, mocker):\n", "    ", "mocker.patch('app.service')", ""),
        ("", "def test_value(mocker):\n", "    ", "mocker.patch.object(Holder, 'service')", ""),
    ],
    ids=(
        "direct",
        "qualified-async",
        "module-alias-method",
        "annotated-nested-async",
        "decorated",
        "fixture",
        "keyword-fixture-patch",
        "fixture-patch-object",
    ),
)
def test_constructor_candidates_preserve_existing_function_discovery_and_resolvers(
    prefix: str,
    opening: str,
    indent: str,
    constructor: str,
    annotation: str,
) -> None:
    source = (
        f"{prefix}{opening}{indent}double{annotation} = {constructor}\n"
        f"{indent}double.return_value = 1\n{indent}double.return_value = 2\n"
    )
    context = PythonFileContext(Path(TEST_PATH), source)
    [diagnostic] = UnusedMockSetup().check_context(context)
    assert diagnostic.code == "SARJ067"


@pytest.mark.parametrize("assignment", ["first = second = provider()", "holder.value = provider()"])
def test_extra_constructor_candidates_keep_the_complete_existing_analysis(assignment: str) -> None:
    context = PythonFileContext(Path(TEST_PATH), f"def test_value():\n    {assignment}\n")
    assert UnusedMockSetup().check_context(context) == []


@pytest.mark.parametrize(
    ("setup", "expected_diags", "removed"),
    [
        ('mocker.patch("app.fetch_total")\n    fetch.return_value = 5', 0, False),
        ("Mock()\n    fetch.return_value = 5", 1, True),
    ],
)
def test_keeps_the_setup_of_a_patched_name_that_later_code_can_reach(
    setup: str, expected_diags: int, removed: bool
) -> None:
    source = (
        f"from unittest.mock import Mock\n\n\ndef test_total_is_lazy(mocker):\n    fetch = {setup}\n    order = Order()\n"
        "    fetch.assert_not_called()\n    assert order.total == 5\n"
    )
    assert len(_check(source)) == expected_diags
    fixed = fix_source(Path(TEST_PATH), source, rule_ids=[UnusedMockSetup.id])
    assert fixed == (source.replace("    fetch.return_value = 5\n", "") if removed else source)


def test_withholds_autofix_for_terminal_mocker_patch_never_called_setup() -> None:
    source = (
        'def test_total_skips_fetch(mocker):\n    fetch = mocker.patch("app.fetch_total")\n'
        "    fetch.return_value = 5\n    order = Order()\n    fetch.assert_not_called()\n"
    )
    assert len(_check(source)) == 1
    assert fix_source(Path(TEST_PATH), source, rule_ids=[UnusedMockSetup.id]) == source


@pytest.mark.parametrize(
    "guard",
    [
        pytest.param("AssertionError", id="assertion-error-type"),
        pytest.param('AssertionError("must not load gpu")', id="assertion-error-instance"),
        pytest.param("RuntimeError", id="runtime-error-type"),
        pytest.param('ValueError("unexpected")', id="value-error-instance"),
    ],
)
def test_exempts_fail_fast_exception_side_effect_paired_with_assert_not_called(guard: str) -> None:
    src = f"""
def test_completed_run_never_loads_gpu(mocker):
    load_gpu = mocker.patch("app.runner.load_gpu")
    load_gpu.side_effect = {guard}
    result = resume_completed_run()
    assert result == "cached"
    load_gpu.assert_not_called()
"""
    assert _check(src) == []


def test_exempts_fail_fast_exception_side_effect_in_patch_keyword() -> None:
    src = """
from unittest.mock import patch

def test_completed_run_never_loads_gpu():
    with patch("app.runner.load_gpu", side_effect=AssertionError("must not run")) as load_gpu:
        result = resume_completed_run()
    assert result == "cached"
    load_gpu.assert_not_called()
"""
    assert _check(src) == []


def test_return_value_set_to_exception_type_is_still_flagged_as_dead() -> None:
    src = """
from unittest.mock import Mock

def test_skips_lookup():
    lookup = Mock()
    lookup.return_value = AssertionError
    handle(request)
    lookup.assert_not_called()
"""
    assert len(_check(src)) == 1


def test_overwritten_fail_fast_exception_side_effect_is_still_flagged() -> None:
    src = """
from unittest.mock import Mock

def test_charge():
    charge = Mock()
    charge.side_effect = AssertionError
    charge.side_effect = RuntimeError
    charge()
"""
    assert len(_check(src)) == 1


def test_flags_with_patch_keyword_config_asserted_not_called_after_with() -> None:
    src = """
from unittest.mock import patch

def test_oversized_attachment_skips_presign():
    with (
        patch("app.storage.get_presigned_url", return_value="https://signed") as presign,
        patch("app.storage.head_object", return_value={"ContentLength": 99_000_000}),
    ):
        result = attach_image("img-1")

    assert result == "too_large"
    presign.assert_not_called()
"""
    [diag] = _check(src)
    assert (diag.line, diag.col) == (6, 9)
    assert "`presign.return_value`" in diag.message
    assert fix_source(Path(TEST_PATH), textwrap.dedent(src), rule_ids=[UnusedMockSetup.id]) == textwrap.dedent(src)


def test_flags_with_patch_keyword_config_asserted_not_called_inside_with() -> None:
    src = """
from unittest.mock import patch

def test_skips_presign():
    with patch("app.storage.get_presigned_url", return_value="https://signed") as presign:
        attach_image("img-1")
        presign.assert_not_called()
"""
    assert len(_check(src)) == 1


def test_flags_with_patch_nested_in_patch_blocks() -> None:
    src = """
from unittest.mock import patch

def test_skips_presign():
    with patch("app.storage.get_presigned_url", return_value="https://signed") as presign:
        with patch("app.storage.head_object", return_value={"ContentLength": 99_000_000}):
            attach_image("img-1")
            presign.assert_not_called()
"""
    assert len(_check(src)) == 1


def test_flags_with_patch_body_assignment_asserted_after_with() -> None:
    src = """
from unittest.mock import patch

def test_skips_presign():
    with patch("app.storage.get_presigned_url") as presign:
        presign.return_value = "https://signed"
        attach_image("img-1")
    presign.assert_not_called()
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "header",
    [
        pytest.param(
            'from unittest.mock import patch\ndef test_x():\n    with patch.object(Storage, "presign", return_value="u") as presign:',
            id="patch-object",
        ),
        pytest.param(
            'from unittest import mock\ndef test_x():\n    with mock.patch.object(Storage, "presign", return_value="u") as presign:',
            id="module-patch-object",
        ),
        pytest.param(
            'def test_x(mocker):\n    with mocker.patch("app.presign", return_value="u") as presign:',
            id="mocker-patch",
        ),
    ],
)
def test_flags_with_patch_object_and_mocker_patch_variants(header: str) -> None:
    src = f"{header}\n        attach_image('img-1')\n    presign.assert_not_called()\n"
    assert len(_check(src)) == 1


def test_flags_with_patch_keyword_immediately_overwritten_in_body() -> None:
    src = """
from unittest.mock import patch

def test_skips_presign():
    with patch("app.storage.get_presigned_url", return_value="first") as presign:
        presign.return_value = "second"
        attach_image("img-1")
"""
    [diag] = _check(src)
    assert "overwritten on line 6" in diag.message
    assert "Remove the overwritten constructor keyword" in diag.message


@pytest.mark.parametrize(
    "src",
    [
        pytest.param(
            """
from unittest.mock import patch

def test_wraps_spy():
    with patch("app.storage.presign", wraps=real_presign, return_value="x") as presign:
        attach_image("img-1")
    presign.assert_not_called()
""",
            id="wraps",
        ),
        pytest.param(
            """
from unittest.mock import patch

def test_new_replacement():
    with patch("app.storage.presign", new=custom_presign, return_value="x") as presign:
        attach_image("img-1")
    presign.assert_not_called()
""",
            id="new-keyword",
        ),
        pytest.param(
            """
from unittest.mock import patch

def test_new_positional():
    with patch("app.storage.presign", custom_presign) as presign:
        presign.return_value = "x"
        attach_image("img-1")
    presign.assert_not_called()
""",
            id="new-positional",
        ),
        pytest.param(
            """
from unittest.mock import patch

def test_patch_object_new_positional():
    with patch.object(Storage, "presign", custom_presign) as presign:
        presign.return_value = "x"
        attach_image("img-1")
    presign.assert_not_called()
""",
            id="patch-object-new-positional",
        ),
        pytest.param(
            """
from unittest.mock import patch

def test_call_after_assert_in_with():
    with patch("app.storage.presign", return_value="x") as presign:
        attach_image("img-1")
        presign.assert_not_called()
    run_more()
""",
            id="effect-after-with",
        ),
        pytest.param(
            """
from unittest.mock import patch

def test_conditional_assert_in_with(flag):
    with patch("app.storage.presign", return_value="x") as presign:
        attach_image("img-1")
        if flag:
            presign.assert_not_called()
""",
            id="conditional-assert",
        ),
        pytest.param(
            """
from unittest.mock import patch
import pytest

def test_assert_inside_pytest_raises():
    with patch("app.storage.presign", return_value="x") as presign:
        with pytest.raises(ValueError):
            attach_image("img-1")
            presign.assert_not_called()
""",
            id="assert-inside-non-patch-cm",
        ),
        pytest.param(
            """
from unittest.mock import patch

def test_reset_mock_before_assert():
    with patch("app.storage.presign", return_value="x") as presign:
        attach_image("img-1")
        presign.reset_mock()
    presign.assert_not_called()
""",
            id="reset-mock",
        ),
    ],
)
def test_with_patch_negative_controls(src: str) -> None:
    assert _check(src) == []


def test_with_patch_assert_after_pytest_raises_still_flags() -> None:
    src = """
from unittest.mock import patch
import pytest

def test_raises_before_presign():
    with patch("app.storage.presign", return_value="x") as presign:
        with pytest.raises(ValueError):
            attach_image("img-1")
        presign.assert_not_called()
"""
    assert len(_check(src)) == 1


def test_flags_patch_decorator_parameter_setup_asserted_not_called() -> None:
    src = textwrap.dedent(
        """
        from unittest.mock import patch

        @patch("app.source.rest_api_resources")
        def test_missing_start_param_skips_resources(mock_resources):
            mock_resources.return_value = ["users"]
            result = validate_manifest({"start_param": None})
            assert result == "invalid"
            mock_resources.assert_not_called()
        """
    )
    [diag] = _check(src)
    assert diag.code == "SARJ067"
    assert "`mock_resources.return_value`" in diag.message
    assert "no fix" in diag.format()
    assert fix_source(Path(TEST_PATH), src, rule_ids=[UnusedMockSetup.id]) == src


def test_flags_patch_object_decorator_on_method_and_pytest_mark_asyncio() -> None:
    src = """
import pytest
from unittest.mock import patch

class TestSync:
    @pytest.mark.asyncio
    @patch.object(Client, "fetch")
    async def test_skips_fetch(self, mock_fetch, db_fixture):
        mock_fetch.return_value = None
        await run_sync(db_fixture)
        mock_fetch.assert_not_awaited()
"""
    assert len(_check(src)) == 1


def test_flags_patch_decorator_keyword_config_asserted_not_called() -> None:
    src = """
from unittest.mock import patch

@patch("app.source.rest_api_resources", return_value=["users"])
def test_skips_resources(mock_resources):
    validate_manifest({"start_param": None})
    mock_resources.assert_not_called()
"""
    [diag] = _check(src)
    assert "`mock_resources.return_value`" in diag.message
    assert fix_source(Path(TEST_PATH), textwrap.dedent(src), rule_ids=[UnusedMockSetup.id]) == textwrap.dedent(src)


@pytest.mark.parametrize(
    "src",
    [
        pytest.param(
            """
from unittest.mock import patch

@parameterized.expand([("a",), ("b",)])
@patch("app.source.rest_api_resources")
def test_param_expand(case, mock_resources):
    case.return_value = 1
    validate_manifest(case)
    case.assert_not_called()
""",
            id="parameterized-expand",
        ),
        pytest.param(
            """
import pytest
from unittest.mock import patch

@pytest.mark.parametrize("case", ["a", "b"])
@patch("app.source.rest_api_resources")
def test_pytest_parametrize(mock_resources, case):
    mock_resources.return_value = ["users"]
    validate_manifest(case)
    mock_resources.assert_not_called()
""",
            id="pytest-parametrize",
        ),
        pytest.param(
            """
from unittest.mock import patch

@patch("app.source.rest_api_resources", wraps=real_fn)
def test_patch_wraps(mock_resources):
    mock_resources.return_value = ["users"]
    validate_manifest()
    mock_resources.assert_not_called()
""",
            id="patch-wraps",
        ),
        pytest.param(
            """
from unittest.mock import patch

@patch("app.source.rest_api_resources", new=fake_resources)
def test_patch_new(fixture_arg):
    fixture_arg.return_value = ["users"]
    validate_manifest()
    fixture_arg.assert_not_called()
""",
            id="patch-new",
        ),
        pytest.param(
            """
from unittest.mock import patch

@patch("app.source.rest_api_resources")
def test_trailing_fixture_not_treated_as_mock(mock_resources, other_fixture):
    other_fixture.return_value = ["users"]
    validate_manifest()
    other_fixture.assert_not_called()
""",
            id="trailing-fixture",
        ),
        pytest.param(
            """
from unittest.mock import patch

@patch("app.cls_dep")
class TestDecoratedClass:
    @patch("app.source.rest_api_resources")
    def test_method(self, mock_resources, mock_cls):
        mock_resources.return_value = ["users"]
        validate_manifest()
        mock_resources.assert_not_called()
""",
            id="decorated-class",
        ),
        pytest.param(
            """
from unittest.mock import patch

class TestStatic:
    @staticmethod
    @patch("app.source.rest_api_resources")
    def test_method(mock_resources):
        mock_resources.return_value = ["users"]
        validate_manifest()
        mock_resources.assert_not_called()
""",
            id="staticmethod",
        ),
    ],
)
def test_patch_decorator_negative_controls(src: str) -> None:
    assert _check(src) == []


def test_flags_dotted_child_mock_with_frozenset_asserted_not_awaited() -> None:
    src = textwrap.dedent(
        """
        from unittest.mock import AsyncMock, patch

        @patch("app.pilots.feature_pilots")
        async def test_rejected_token_skips_pilot_lookup(feature_pilots):
            feature_pilots.for_user.return_value = frozenset({"quick_transfers"})

            status = await handle_request(token="invalid")

            assert status == 401
            feature_pilots.for_user.assert_not_awaited()
        """
    )
    [diag] = _check(src)
    assert diag.code == "SARJ067"
    assert "`feature_pilots.for_user.return_value`" in diag.message
    assert "no fix" in diag.format()
    assert fix_source(Path(TEST_PATH), src, rule_ids=[UnusedMockSetup.id]) == src


def test_call_arg_passed_dotted_child_mock_is_treated_as_escaped() -> None:
    src = """
from unittest.mock import AsyncMock

async def test_rejected_token_skips_pilot_lookup():
    feature_pilots = AsyncMock()
    feature_pilots.for_user.return_value = frozenset({"quick_transfers"})

    status = await handle_request(token="invalid", feature_pilots=feature_pilots)

    assert status == 401
    feature_pilots.for_user.assert_not_awaited()
"""
    assert _check(src) == []


def test_flags_dotted_child_mock_overwrite() -> None:
    src = """
from unittest.mock import MagicMock

def test_overwrite_child():
    client = MagicMock()
    client.api.fetch.return_value = 1
    client.api.fetch.return_value = 2
    assert client.api.fetch() == 2
"""
    [diag] = _check(src)
    assert "`client.api.fetch.return_value`" in diag.message


def test_mocker_patch_dotted_child_withholds_autofix() -> None:
    src = textwrap.dedent(
        """
        def test_skips_child(mocker):
            client = mocker.patch("app.client")
            client.for_user.return_value = frozenset({"a"})
            handle_request()
            client.for_user.assert_not_called()
        """
    )
    assert len(_check(src)) == 1
    assert fix_source(Path(TEST_PATH), src, rule_ids=[UnusedMockSetup.id]) == src


@pytest.mark.parametrize(
    "src",
    [
        pytest.param(
            """
from unittest.mock import Mock

def test_parent_assert_does_not_match_child_config():
    client = Mock()
    client.for_user.return_value = 1
    handle_request(client)
    client.assert_not_called()
""",
            id="child-config-parent-assert",
        ),
        pytest.param(
            """
from unittest.mock import Mock

def test_child_assert_does_not_match_parent_config():
    client = Mock()
    client.return_value = 1
    handle_request(client)
    client.for_user.assert_not_called()
""",
            id="parent-config-child-assert",
        ),
        pytest.param(
            """
from unittest.mock import Mock

def test_child_return_value_read_before_assert():
    client = Mock()
    client.for_user.return_value = 1
    assert client.for_user.return_value == 1
    client.for_user.assert_not_called()
""",
            id="child-config-read",
        ),
        pytest.param(
            """
from unittest.mock import Mock

def test_parent_reset_mock_exempts_child():
    client = Mock()
    client.for_user.return_value = 1
    handle_request(client)
    client.reset_mock()
    client.for_user.assert_not_called()
""",
            id="parent-reset-mock",
        ),
        pytest.param(
            """
from unittest.mock import Mock

def test_child_reset_mock_exempts_child():
    client = Mock()
    client.for_user.return_value = 1
    handle_request(client)
    client.for_user.reset_mock()
    client.for_user.assert_not_called()
""",
            id="child-reset-mock",
        ),
        pytest.param(
            """
from unittest.mock import Mock

def test_explicit_constructor_child_excluded():
    client = Mock(for_user=custom_child)
    client.for_user.return_value = 1
    handle_request(client)
    client.for_user.assert_not_called()
""",
            id="explicit-constructor-child",
        ),
        pytest.param(
            """
from unittest.mock import Mock

def test_unhashable_frozenset_element_excluded():
    client = Mock()
    client.for_user.return_value = frozenset([[1]])
    handle_request(client)
    client.for_user.assert_not_called()
""",
            id="unhashable-frozenset",
        ),
    ],
)
def test_dotted_child_negative_controls(src: str) -> None:
    assert _check(src) == []


@pytest.mark.parametrize("literal", ["-1", "+1", "-3.5", "~1"])
def test_flags_unary_literal_overwritten_mock_setup(literal: str) -> None:
    src = textwrap.dedent(
        f"""
        from unittest.mock import Mock

        def test_charge():
            charge = Mock()
            charge.return_value = {literal}
            charge.return_value = 2
            assert charge() == 2
        """
    )
    [diag] = _check(src)
    assert "`charge.return_value`" in diag.message
    fixed = fix_source(Path(TEST_PATH), src, rule_ids=[UnusedMockSetup.id])
    assert f"charge.return_value = {literal}" not in fixed
    assert _check(fixed) == []


def test_invalid_invert_float_unary_op_is_not_treated_as_safe_literal() -> None:
    src = """
from unittest.mock import Mock

def test_charge():
    charge = Mock()
    charge.return_value = ~1.5
    charge.return_value = 2
"""
    assert _check(src) == []


def test_helper_reset_mock_exempts_call_arg_passed_mock() -> None:
    src = """
from unittest.mock import Mock

def _run_phase_one_and_reset(client):
    assert client.fetch() == "data"
    client.reset_mock()

def test_second_phase_skips_fetch():
    client = Mock()
    client.fetch.return_value = "data"
    _run_phase_one_and_reset(client)
    assert _run_phase_two(client) == "skipped"
    client.fetch.assert_not_called()
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "tail",
    [
        pytest.param('assert cache["k"] == "cached"', id="subscript"),
        pytest.param('assert cache.value == "cached"', id="property-attribute"),
        pytest.param('assert "k" in cache', id="contains-operator"),
        pytest.param('assert cache == "cached"', id="equality-operator"),
        pytest.param("assert cache", id="bool-protocol"),
    ],
)
def test_trailing_dunder_effect_after_assert_not_called_exempts_passed_mock(tail: str) -> None:
    src = f"""
from unittest.mock import Mock

def test_cache_loads_lazily():
    loader = Mock()
    loader.return_value = "cached"
    cache = LazyCache(loader)
    cache.warm_if_needed()
    loader.assert_not_called()
    {tail}
"""
    assert _check(src) == []


def test_trailing_subscript_inside_with_patch_exempts_patch_setup() -> None:
    src = """
from unittest.mock import patch

def test_cache_loads_lazily():
    with patch("app.load", return_value="cached") as loader:
        cache = LazyCache()
        cache.warm_if_needed()
        loader.assert_not_called()
        assert cache["k"] == "cached"
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "src",
    [
        pytest.param(
            """
from unittest.mock import Mock

def test_cleanup_runs_only_on_exit():
    cleanup = Mock()
    with Resource(on_exit=cleanup) as res:
        cleanup.return_value = "cleaned"
        cleanup.assert_not_called()
    assert res.exit_result == "cleaned"
""",
            id="sync-with-exit",
        ),
        pytest.param(
            """
from unittest.mock import Mock

def test_cleanup_runs_on_exit_without_trailing_assert():
    cleanup = Mock()
    with Resource(on_exit=cleanup):
        cleanup.return_value = "cleaned"
        cleanup.assert_not_called()
""",
            id="sync-with-exit-no-trailing-assert",
        ),
        pytest.param(
            """
from unittest.mock import AsyncMock

async def test_async_cleanup_runs_on_aexit():
    cleanup = AsyncMock()
    async with AsyncResource(on_exit=cleanup):
        cleanup.return_value = "cleaned"
        cleanup.assert_not_awaited()
""",
            id="async-with-aexit",
        ),
        pytest.param(
            """
from unittest.mock import Mock

def test_cleanup_runs_in_finally():
    cleanup = Mock()
    try:
        cleanup.return_value = "cleaned"
        cleanup.assert_not_called()
    finally:
        cleanup()
""",
            id="try-finally",
        ),
    ],
)
def test_assert_not_called_inside_post_exit_block_is_exempt(src: str) -> None:
    assert _check(src) == []


@pytest.mark.parametrize(
    "guard",
    [
        pytest.param("[AssertionError]", id="list-type"),
        pytest.param('[AssertionError("boom")]', id="list-instance"),
        pytest.param('(RuntimeError("boom"), ValueError)', id="tuple-mixed"),
    ],
)
def test_exempts_fail_fast_exception_sequence_side_effect_guard(guard: str) -> None:
    src = f"""
def test_completed_run_never_loads_gpu(mocker):
    load_gpu = mocker.patch("app.runner.load_gpu")
    load_gpu.side_effect = {guard}
    result = resume_completed_run()
    assert result == "cached"
    load_gpu.assert_not_called()
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "non_guard",
    [
        pytest.param("[]", id="empty-list"),
        pytest.param("[1, AssertionError]", id="mixed-value-and-exception"),
    ],
)
def test_non_fail_fast_sequence_side_effect_is_still_flagged(non_guard: str) -> None:
    src = f"""
from unittest.mock import Mock

def test_skips_lookup():
    lookup = Mock()
    lookup.side_effect = {non_guard}
    handle(request)
    lookup.assert_not_called()
"""
    assert len(_check(src)) == 1


def test_flags_patch_decorator_keyword_overwritten_on_first_statement() -> None:
    src = textwrap.dedent(
        """
        from unittest.mock import patch

        @patch("app.send", return_value=1)
        def test_send_overwrites_decorator_return_value(send):
            send.return_value = 2
            assert call_send() == 2
        """
    )
    [diag] = _check(src)
    assert "`send.return_value`" in diag.message
    assert "overwritten on line 6" in diag.message
    assert "Remove the overwritten constructor keyword" in diag.message
    assert fix_source(Path(TEST_PATH), src, rule_ids=[UnusedMockSetup.id]) == src


def test_patch_decorator_keyword_used_before_reassignment_is_exempt() -> None:
    src = """
from unittest.mock import patch

@patch("app.send", return_value=1)
def test_send_uses_first_value(send):
    assert call_send() == 1
    send.return_value = 2
    assert call_send() == 2
"""
    assert _check(src) == []


def test_flags_configure_mock_overwritten_before_use_as_review_only() -> None:
    src = textwrap.dedent(
        """
        from unittest.mock import Mock

        def test_configure_mock_overwritten():
            refund = Mock()
            refund.configure_mock(return_value=10)
            refund.return_value = 20
            assert refund() == 20
        """
    )
    [diag] = _check(src)
    assert "`refund.return_value`" in diag.message
    assert "overwritten on line 7" in diag.message
    assert fix_source(Path(TEST_PATH), src, rule_ids=[UnusedMockSetup.id]) == src


def test_configure_mock_used_before_overwrite_is_exempt() -> None:
    src = """
from unittest.mock import Mock

def test_configure_mock_used():
    refund = Mock()
    refund.configure_mock(return_value=10)
    assert refund() == 10
    refund.return_value = 20
    assert refund() == 20
"""
    assert _check(src) == []


def test_flags_with_patch_overwrite_across_sibling_unnamed_patch() -> None:
    src = """
from unittest.mock import patch

def test_second_unnamed_patch_does_not_wipe_pending_overwrite():
    with (
        patch("app.a", return_value=1) as a,
        patch("app.b"),
    ):
        a.return_value = 2
        assert call_a() == 2
"""
    [diag] = _check(src)
    assert "`a.return_value`" in diag.message
    assert "overwritten on line 9" in diag.message


def test_non_patch_sibling_context_manager_clears_pending_overwrite() -> None:
    src = """
from unittest.mock import patch

def test_custom_cm_can_observe_first_patch():
    with (
        patch("app.a", return_value=1) as a,
        custom_cm(),
    ):
        a.return_value = 2
        assert call_a() == 2
"""
    assert _check(src) == []


def test_cross_module_helper_passed_mock_is_exempt() -> None:
    src = """
from unittest.mock import Mock
from helpers import run_phase_one_and_reset

def test_second_phase_skips_fetch():
    client = Mock()
    client.fetch.return_value = "data"
    run_phase_one_and_reset(client)
    client.fetch.assert_not_called()
"""
    assert _check(src) == []


def test_mocker_patch_with_trailing_property_read_is_exempt() -> None:
    src = """
def test_lazy_property_with_mocker_patch(mocker):
    fetch = mocker.patch("app._fetch")
    fetch.return_value = "fresh"
    box = Box()
    fetch.assert_not_called()
    assert box.value == "fresh"
"""
    assert _check(src) == []


def test_add_cleanup_teardown_callback_passed_mock_is_exempt() -> None:
    src = """
import unittest
from unittest.mock import Mock

class TestTeardownCleanup(unittest.TestCase):
    def test_cleanup_runs_only_during_teardown(self):
        cleanup = Mock()
        cleanup.return_value = "cleaned"
        self.addCleanup(verify_cleanup, cleanup)
        cleanup.assert_not_called()
"""
    assert _check(src) == []


def test_flags_configure_mock_asserted_never_called_as_review_only() -> None:
    src = textwrap.dedent(
        """
        from unittest.mock import Mock

        def test_configure_mock_unused_before_assert_not_called():
            lookup = Mock()
            lookup.configure_mock(return_value="unused")
            lookup.assert_not_called()
        """
    )
    [diag] = _check(src)
    assert "`lookup.return_value`" in diag.message
    assert fix_source(Path(TEST_PATH), src, rule_ids=[UnusedMockSetup.id]) == src


def test_configure_mock_fail_fast_side_effect_guard_is_exempt() -> None:
    src = """
from unittest.mock import Mock

def test_configure_mock_guard():
    lookup = Mock()
    lookup.configure_mock(side_effect=AssertionError("must not call"))
    handle(request)
    lookup.assert_not_called()
"""
    assert _check(src) == []


def test_flags_configure_mock_with_extra_benign_kwargs_overwritten() -> None:
    src = textwrap.dedent(
        """
        from unittest.mock import Mock

        def test_configure_mock_extra_kwarg_overwritten():
            refund = Mock()
            refund.configure_mock(name="refund", return_value=10)
            refund.return_value = 20
            assert refund() == 20
        """
    )
    [diag] = _check(src)
    assert "`refund.return_value`" in diag.message
    assert "overwritten on line 7" in diag.message
    assert fix_source(Path(TEST_PATH), src, rule_ids=[UnusedMockSetup.id]) == src


def test_configure_mock_assigned_child_excludes_auto_child_assumption() -> None:
    src = """
from unittest.mock import Mock

def test_configure_mock_child_target():
    client = Mock()
    client.configure_mock(for_user=Target())
    client.for_user.return_value = 1
    client.for_user.assert_not_called()
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    ("src", "expected_diags"),
    [
        pytest.param(
            """
from unittest.mock import patch

def test_sole_statement_in_with():
    with patch("app.fetch") as mock_fetch:
        mock_fetch.return_value = 1
    mock_fetch.assert_not_called()
""",
            1,
            id="sole-statement-in-with",
        ),
        pytest.param(
            """
from unittest.mock import patch

def test_all_statements_in_with_flagged():
    with patch("app.fetch") as mock_fetch:
        mock_fetch.return_value = 1
        mock_fetch.side_effect = [2]
    mock_fetch.assert_not_called()
""",
            2,
            id="all-statements-in-with",
        ),
        pytest.param(
            """
from unittest.mock import Mock

def test_multiline_assign_with_interior_comment():
    m = Mock()
    m.return_value = [
        1,  # keep this note
        2,
    ]
    m.return_value = [3]
    assert m() == [3]
""",
            1,
            id="multiline-interior-comment",
        ),
    ],
)
def test_autofix_withholds_edits_that_would_empty_block_or_drop_comments(src: str, expected_diags: int) -> None:
    dedented = textwrap.dedent(src)
    assert len(_check(dedented)) == expected_diags
    fixed = fix_source(Path(TEST_PATH), dedented, rule_ids=[UnusedMockSetup.id])
    assert fixed == dedented
    assert len(_check(fixed)) == expected_diags


@pytest.mark.parametrize(
    ("src", "expected_diags"),
    [
        pytest.param(
            """
from unittest.mock import Mock, patch

def test_sole_local_mock_statement_in_with():
    m = Mock()
    with patch("app.other"):
        m.return_value = 1
    m.assert_not_called()
""",
            1,
            id="sole-local-mock-in-with",
        ),
        pytest.param(
            """
from unittest.mock import Mock, patch

def test_all_local_mock_statements_in_with():
    m = Mock()
    with patch("app.other"):
        m.return_value = 1
        m.side_effect = [2]
    m.assert_not_called()
""",
            2,
            id="all-local-mock-in-with",
        ),
    ],
)
def test_autofix_withholds_local_mock_edits_that_would_empty_block(src: str, expected_diags: int) -> None:
    dedented = textwrap.dedent(src)
    diags = _check(dedented)
    assert len(diags) == expected_diags
    assert all("no fix" not in diag.format() for diag in diags)
    fixed = fix_source(Path(TEST_PATH), dedented, rule_ids=[UnusedMockSetup.id])
    assert fixed == dedented
    assert len(_check(fixed)) == expected_diags


@pytest.mark.parametrize(
    "src",
    [
        pytest.param(
            """
from unittest.mock import patch

@patch("app.gateway.charge")
def _run_checkout(recorder, mock_charge):
    recorder.return_value = 1
    recorder.return_value = 2
    return recorder, mock_charge()
""",
            id="non-test-helper",
        ),
        pytest.param(
            """
from unittest.mock import patch

def test_nested():
    @patch("app.b", return_value=1)
    def test_inner(obj, mock_b):
        obj.return_value = 2
        return mock_b()
    assert test_inner(object()) == 1
""",
            id="nested-function",
        ),
        pytest.param(
            """
from unittest.mock import patch

class TestSuite:
    @patch("app.b", return_value=1)
    def _helper(self, obj, mock_b):
        obj.return_value = 2
        return mock_b()
""",
            id="class-helper-method",
        ),
    ],
)
def test_patch_decorator_ignores_non_test_or_nested_functions(src: str) -> None:
    assert _check(src) == []


@pytest.mark.parametrize(
    "src",
    [
        pytest.param(
            """
from unittest.mock import Mock

def test_attach_mock_child():
    m = Mock()
    m.attach_mock(CustomPropObj(), "child")
    m.child.return_value = 1
    m.child.return_value = 2
""",
            id="attach-mock",
        ),
        pytest.param(
            """
from unittest.mock import Mock

def test_configure_mock_starred_kwargs():
    m = Mock()
    m.configure_mock(**{"child": CustomPropObj()})
    m.child.return_value = 1
    m.child.return_value = 2
""",
            id="configure-mock-starred",
        ),
    ],
)
def test_attach_mock_and_unpacked_configure_mock_exclude_auto_children(src: str) -> None:
    assert _check(src) == []


@pytest.mark.parametrize("method", ["resetall", "stopall"])
def test_mocker_bulk_reset_or_stopall_exempts_mocker_origins(method: str) -> None:
    src = f"""
def test_mocker_bulk_reset(mocker):
    mock_fetch = mocker.patch("app.fetch", return_value=1)
    assert run_phase_one() == 1
    mocker.{method}()
    run_phase_two()
    mock_fetch.assert_not_called()
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "src",
    [
        pytest.param(
            """
from unittest.mock import patch

def test_short_circuit(mode):
    with patch("app.fn", return_value=1) as mock_fn:
        if mode == "fast":
            assert run() == 1
        assert mode == "fast" or mock_fn.assert_not_called() is None
""",
            id="short-circuit-or",
        ),
        pytest.param(
            """
def test_augassign(mocker):
    mock_fn = mocker.patch("app.fn", return_value=1)
    obj = make_obj()
    mock_fn.assert_not_called()
    obj += 1
""",
            id="augassign-after-assert",
        ),
        pytest.param(
            """
def test_unpack(mocker):
    mock_fn = mocker.patch("app.fn", return_value=1)
    gen = make_gen()
    mock_fn.assert_not_called()
    a, b = gen
""",
            id="unpack-after-assert",
        ),
    ],
)
def test_short_circuit_and_post_assert_protocol_operations_are_exempt(src: str) -> None:
    assert _check(src) == []
