from pathlib import Path, PurePosixPath
import textwrap
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language, relative_path

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_injected_dependency_over_monkeypatch import (
    PreferInjectedDependencyOverMonkeypatch,
)
from sarj_python_lint.rules.prefer_monkeypatch_for_process_state_in_test import (
    PreferMonkeypatchForProcessStateInTest,
)


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


TEST_PATH = "python/service/tests/test_process_state.py"


def _check(source: str, path: str | PurePosixPath = TEST_PATH) -> list[Diagnostic]:
    return PreferMonkeypatchForProcessStateInTest().check(Path(path), textwrap.dedent(source))


_PUBLIC_EXAMPLES = PreferMonkeypatchForProcessStateInTest.public_examples()

_DESTRUCTIVE_TEARDOWN_CASES = tuple(
    EvaluationCase(
        case_id=case_id,
        language=Language.PYTHON,
        source=(f"import sys\nimport pytest\n\n@pytest.fixture\ndef registry_entry():\n    yield\n    {statement}\n"),
        expected=ExpectedOutcome.MATCH,
        path=relative_path(TEST_PATH),
    )
    for case_id, statement in (
        ("teardown-pop-can-delete-preexisting-entry", 'sys.modules.pop("optional", None)'),
        ("teardown-delete-can-delete-preexisting-entry", 'del sys.modules["optional"]'),
        ("teardown-assignment-can-overwrite-preexisting-entry", 'sys.modules["optional"] = fake'),
        ("teardown-insertion-can-leak-import-path", "sys.path.insert(0, plugin_path)"),
    )
)


@pytest.mark.parametrize(
    "case", _DESTRUCTIVE_TEARDOWN_CASES, ids=tuple(case.case_id for case in _DESTRUCTIVE_TEARDOWN_CASES)
)
def test_fixture_teardown_does_not_prove_process_state_restoration(case: EvaluationCase) -> None:
    diagnostics = _check(case.source, case.path)
    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ446"
    assert diagnostics[0].severity.value == "error"
    assert diagnostics[0].line == 7


def test_diagnostic_establishes_restoration_before_mutation() -> None:
    diagnostics = _check("import sys\n\ndef helper():\n    del sys.modules['optional']\n")
    assert len(diagnostics) == 1
    assert "before the setup mutation" in diagnostics[0].message
    assert "original state" in diagnostics[0].message


def test_teardown_monkeypatch_can_reinstall_a_temporary_entry(request: pytest.FixtureRequest) -> None:
    temporary = object()
    registry = {"optional": temporary}
    patcher = pytest.MonkeyPatch()

    def verify_final_state() -> None:
        assert registry["optional"] is temporary

    request.addfinalizer(verify_final_state)
    request.addfinalizer(patcher.undo)
    patcher.delitem(registry, "optional")
    assert "optional" not in registry


def test_setup_monkeypatch_restores_the_original_entry_after_failure() -> None:
    original = object()
    registry = {"optional": original}

    def fail_setup() -> None:
        with pytest.MonkeyPatch.context() as patcher:
            patcher.setitem(registry, "optional", object())
            message = "setup failed"
            raise RuntimeError(message)

    with pytest.raises(RuntimeError, match="setup failed"):
        fail_setup()
    assert registry["optional"] is original


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, example.focus_path)) == example.expected_count


@pytest.mark.parametrize(
    ("statement", "message_part"),
    [
        ("os.chdir(tmp_path)", "monkeypatch.chdir"),
        ("sys.path.insert(0, str(tmp_path))", "monkeypatch.syspath_prepend"),
        ('sys.modules["optional"] = fake', "monkeypatch.setitem"),
        ('del sys.modules["optional"]', "monkeypatch.delitem"),
        ('sys.modules.pop("optional", None)', "monkeypatch.delitem"),
    ],
)
def test_reports_supported_direct_process_state_mutations(statement: str, message_part: str) -> None:
    diagnostics = _check(f"""
        import os
        import sys

        def helper():
            {statement}
    """)
    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ446"
    assert diagnostics[0].severity.value == "error"
    assert message_part in diagnostics[0].message


def test_reports_multiple_mutations_in_source_order() -> None:
    diagnostics = _check("""
        import os
        import sys

        def test_loader():
            os.chdir(tmp_path)
            sys.modules["optional"] = fake
    """)
    assert [(diagnostic.line, diagnostic.col) for diagnostic in diagnostics] == [(6, 5), (7, 5)]


@pytest.mark.parametrize(
    "source",
    [
        "import os as operating_system\n\ndef helper():\n    operating_system.chdir(target)",
        "from os import chdir as change_directory\n\ndef helper():\n    change_directory(target)",
        "import sys as runtime\n\ndef helper():\n    runtime.modules['optional'] = fake",
        "from sys import modules as registry\n\ndef helper():\n    registry['optional'] = fake",
        "from sys import path as import_path\n\ndef helper():\n    import_path.insert(0, target)",
        "def helper():\n    import sys as runtime\n    runtime.modules['optional'] = fake",
    ],
)
def test_resolves_import_aliases(source: str) -> None:
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "import os\n\nos.chdir(target)",
        "import sys\n\nsys.path.insert(0, target)",
        "import sys\n\nsys.modules['optional'] = fake",
        "import sys\n\nclass Bootstrap:\n    sys.modules['optional'] = fake",
    ],
)
def test_allows_module_and_class_bootstrap(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "statement",
    [
        'os.environ["REGION"] = "test"',
        'os.environ.update({"REGION": "test"})',
        "sys.path.append(target)",
        "sys.path.insert(1, target)",
        "sys.argv.append('--debug')",
        "warnings.simplefilter('error')",
        "locale.setlocale(locale.LC_ALL, 'C')",
    ],
)
def test_leaves_other_process_state_to_its_owner(statement: str) -> None:
    assert (
        _check(f"""
        import locale
        import os
        import sys
        import warnings

        def helper():
            {statement}
    """)
        == []
    )


@pytest.mark.parametrize(
    "statement",
    [
        "monkeypatch.chdir(target)",
        "monkeypatch.syspath_prepend(target)",
        'monkeypatch.setitem(sys.modules, "optional", fake)',
        'monkeypatch.delitem(sys.modules, "optional", raising=False)',
    ],
)
def test_allows_pytest_restoring_helpers(statement: str) -> None:
    assert (
        _check(f"""
        import sys

        def helper(monkeypatch):
            {statement}
    """)
        == []
    )


def test_allows_consumed_modules_pop_result() -> None:
    assert (
        _check("""
        import sys

        def helper():
            previous = sys.modules.pop("optional", None)
            return previous
    """)
        == []
    )


@pytest.mark.parametrize(
    "source",
    [
        "import os\n\ndef helper(os):\n    os.chdir(target)",
        "import sys\n\ndef helper(sys):\n    sys.modules['optional'] = fake",
        "import os\n\ndef helper():\n    os = CustomOS()\n    os.chdir(target)",
        "import sys\n\ndef helper():\n    sys = registry\n    sys.modules['optional'] = fake",
    ],
)
def test_ignores_shadowed_or_rebound_imports(source: str) -> None:
    assert _check(source) == []


def test_ignores_statically_local_name_before_later_assignment() -> None:
    assert (
        _check("""
        import sys

        def helper():
            sys.modules["optional"] = fake
            sys = registry
    """)
        == []
    )


def test_nested_helper_is_analyzed_once() -> None:
    diagnostics = _check("""
        import sys

        def test_loader():
            def install():
                sys.modules["optional"] = fake
            install()
    """)
    assert len(diagnostics) == 1
    assert diagnostics[0].line == 6


def test_allows_matching_try_finally_registry_restoration() -> None:
    assert (
        _check("""
        import sys

        def helper():
            try:
                sys.modules["optional"] = fake
                exercise()
            finally:
                del sys.modules["optional"]
    """)
        == []
    )


def test_allows_matching_try_finally_path_restoration() -> None:
    assert (
        _check("""
        import sys

        def helper():
            try:
                sys.path.insert(0, plugin_path)
                exercise()
            finally:
                sys.path.remove(plugin_path)
    """)
        == []
    )


def test_different_finally_key_does_not_hide_registry_leak() -> None:
    diagnostics = _check("""
        import sys

        def helper():
            try:
                sys.modules["optional"] = fake
            finally:
                del sys.modules["other"]
    """)
    assert len(diagnostics) == 2


def test_exact_suppression_is_honored_by_runner(tmp_path: Path) -> None:
    source = textwrap.dedent("""
        import sys

        def helper():
            sys.modules["optional"] = fake  # sarj-noqa: SARJ446 -- loader contract owns this process-global registry entry.
    """)
    file = tmp_path / "tests" / "test_loader.py"
    file.parent.mkdir()
    file.write_text(source)
    assert analyze([PreferMonkeypatchForProcessStateInTest.id], [file]) == []


def test_recommended_helpers_do_not_conflict_with_sarj445() -> None:
    source = textwrap.dedent("""
        import sys

        def test_loader(monkeypatch):
            monkeypatch.chdir(target)
            monkeypatch.syspath_prepend(plugin_path)
            monkeypatch.setitem(sys.modules, "optional", fake)
            monkeypatch.delitem(sys.modules, "legacy", raising=False)
    """)
    assert _check(source) == []
    assert PreferInjectedDependencyOverMonkeypatch().check(Path(TEST_PATH), source) == []


def test_non_test_generated_and_malformed_files_are_ignored() -> None:
    source = "import sys\n\ndef helper():\n    sys.modules['optional'] = fake\n"
    assert _check(source, "python/service/runtime.py") == []
    assert _check(f"# Generated file; do not edit\n{source}") == []
    assert _check("def broken(") == []


_TEARDOWN_CASES = (
    EvaluationCase(
        "fixture-loop-cleanup",
        Language.PYTHON,
        "import pytest, sys\n@pytest.fixture(autouse=True)\ndef loaded():\n    yield\n    for key in keys:\n        sys.modules.pop(key, None)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "async-fixture",
        Language.PYTHON,
        "import pytest_asyncio as pa, os\n@pa.fixture\nasync def loaded():\n    yield\n    os.chdir(previous)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "setup-still-reports",
        Language.PYTHON,
        "import pytest, sys\n@pytest.fixture\ndef loaded():\n    sys.modules.pop('temporary', None)\n    yield\n    sys.modules.pop('temporary', None)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "nested-helper-not-teardown-proof",
        Language.PYTHON,
        "import pytest, sys\n@pytest.fixture\ndef loaded():\n    yield\n    def cleanup():\n        sys.modules.pop('temporary', None)\n    cleanup()\n",
        ExpectedOutcome.MATCH,
    ),
)


@pytest.mark.parametrize("case", _TEARDOWN_CASES, ids=tuple(case.case_id for case in _TEARDOWN_CASES))
def test_yield_does_not_establish_cleanup_ownership(case: EvaluationCase) -> None:
    assert len(_check(case.source)) == (2 if case.case_id == "setup-still-reports" else 1)


_IMPORT_PROVENANCE_CASES = (
    EvaluationCase(
        "conflicting-local-imports",
        Language.PYTHON,
        "import sys\ndef test_registry():\n    import custom_registry as sys\n    import other_registry as sys\n    sys.modules['entry'] = object()\n",
    ),
    EvaluationCase(
        "conditional-local-import",
        Language.PYTHON,
        "import sys\ndef test_registry():\n    if enabled:\n        import custom_registry as sys\n    sys.modules['entry'] = object()\n",
    ),
    EvaluationCase(
        "nested-fixture-shadow",
        Language.PYTHON,
        "import sys\ndef test_registry(sys):\n    def mutate():\n        sys.modules['entry'] = object()\n    mutate()\n",
    ),
    EvaluationCase(
        "nested-import-shadow",
        Language.PYTHON,
        "import sys\ndef test_registry():\n    import custom_registry as sys\n    def mutate():\n        sys.modules['entry'] = object()\n    mutate()\n",
    ),
    EvaluationCase(
        "nested-standard-import",
        Language.PYTHON,
        "def test_registry():\n    import sys\n    def mutate():\n        sys.modules['entry'] = object()\n    mutate()\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "local-replacement-import",
        Language.PYTHON,
        "import sys\ndef test_registry():\n    import custom_registry as sys\n    sys.modules['entry'] = object()\n",
    ),
    EvaluationCase(
        "local-pattern-capture",
        Language.PYTHON,
        "import sys\ndef test_registry(source):\n    match source:\n        case sys:\n            sys.modules['entry'] = object()\n",
    ),
    EvaluationCase(
        "local-exception-capture",
        Language.PYTHON,
        "import sys\ndef test_registry():\n    try:\n        action()\n    except Exception as sys:\n        sys.modules['entry'] = object()\n",
    ),
    EvaluationCase(
        "module-pattern-capture",
        Language.PYTHON,
        "import sys\nmatch source:\n    case sys:\n        pass\ndef test_registry():\n    sys.modules['entry'] = object()\n",
    ),
    EvaluationCase(
        "local-standard-import",
        Language.PYTHON,
        "import sys\ndef test_registry():\n    import sys\n    sys.modules['entry'] = object()\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "unrelated-capture",
        Language.PYTHON,
        "import sys\ndef test_registry(source):\n    match source:\n        case other:\n            sys.modules['entry'] = object()\n",
        ExpectedOutcome.MATCH,
    ),
)


@pytest.mark.parametrize("case", _IMPORT_PROVENANCE_CASES, ids=tuple(case.case_id for case in _IMPORT_PROVENANCE_CASES))
def test_process_mutation_requires_standard_import_provenance(case: EvaluationCase) -> None:
    assert bool(_check(case.source)) is (case.expected is ExpectedOutcome.MATCH)


def test_reports_each_unscoped_mock_at_collection_in_source_order() -> None:
    diagnostics = _check("""
        import sys
        from unittest.mock import MagicMock

        sys.modules.setdefault("optional", MagicMock())
        sys.modules.setdefault("optional.api", MagicMock())
        import optional
    """)
    assert [(item.line, item.col, item.code, item.severity.value) for item in diagnostics] == [
        (5, 1, "SARJ446", "error"),
        (6, 1, "SARJ446", "error"),
    ]
    assert "patch.dict(sys.modules)" in diagnostics[0].message


@pytest.mark.parametrize(
    ("imports", "statement"),
    [
        ("import sys as runtime, unittest.mock as m", "runtime.modules.setdefault('sdk', m.Mock(version=17))"),
        ("from sys import modules as cache\nfrom unittest import mock", "cache.setdefault('sdk', mock.AsyncMock())"),
        ("from unittest.mock import NonCallableMock as Fake", "sys.modules.setdefault('sdk', Fake())"),
        ("import unittest.mock", "sys.modules.setdefault('sdk', unittest.mock.NonCallableMagicMock())"),
    ],
    ids=["module-alias", "registry-alias", "factory-alias", "qualified"],
)
def test_resolves_mock_bootstrap_imports(imports: str, statement: str) -> None:
    [diagnostic] = _check(f"import sys\n{imports}\n{statement}\n")
    assert diagnostic.code == "SARJ446"


def test_bootstrap_requires_a_direct_unscoped_mock(subtests: pytest.Subtests) -> None:
    for statement in (
        "with patch.dict(sys.modules):\n    sys.modules.setdefault('sdk', Mock())",
        "try:\n    sys.modules.setdefault('sdk', Mock())\nfinally:\n    sys.modules.pop('sdk', None)",
        "import sdk as local\nsys.modules.setdefault('sdk', Mock())",
        "import sdk.client\nsys.modules.setdefault('sdk', Mock())",
        "from sdk import client\nsys.modules.setdefault('sdk', Mock())",
        "from sdk.client import local\nsys.modules.setdefault('sdk', Mock())",
        "from company import sdk\nsys.modules.setdefault('company.sdk', Mock())",
        "import pytest\npytest.importorskip('sdk')\nsys.modules.setdefault('sdk', Mock())",
        "from importlib import import_module\nimport_module('sdk')\nsys.modules.setdefault('sdk', Mock())",
        "sys.modules.setdefault('sdk', Mock(spec=__import__('sdk')))",
        "sys.modules.setdefault('sdk', Mock(__import__('sdk')))",
        "saved = sys.modules.setdefault('sdk', Mock())",
        "sys.modules.setdefault('sdk', Mock(**None))",
        "from ..sdk import client\nsys.modules.setdefault('module.sdk', Mock())",
        "sys.modules.setdefault('__main__', Mock())",
        "sys.modules.setdefault('builtins', Mock())",
        "from sys import modules\nmodules.setdefault('sys', Mock())",
        "sys.modules.setdefault('sdk', real_module)",
        "sys.modules.setdefault('sdk', make_module())",
        "sys.modules.setdefault('sdk')",
        "sys.modules.setdefault(key, Mock())",
        "sys.modules.setdefault('sdk', Mock(), unexpected=True)",
        "sys.modules.get('sdk', Mock())",
        "other.modules.setdefault('sdk', Mock())",
        "sys = runtime\nsys.modules.setdefault('sdk', Mock())",
        "sys.modules = registry\nsys.modules.setdefault('sdk', Mock())",
        "from custom import Mock\nsys.modules.setdefault('sdk', Mock())",
        "from custom import *\nsys.modules.setdefault('sdk', Mock())",
        "sys.modules.setdefault('sdk', Factory())\nfrom unittest.mock import Mock as Factory",
        "if enabled:\n    from unittest.mock import Mock as Factory\nsys.modules.setdefault('sdk', Factory())",
        "sys.modules.setdefault('sdk', custom.Mock())",
        "sys.modules.setdefault('sdk', make().Mock())",
        "sys.modules.setdefault('sdk', sys.modules['client']())",
        "if enabled:\n    from custom import Mock\nsys.modules.setdefault('sdk', Mock())",
        "class Bootstrap:\n    sys.modules.setdefault('sdk', Mock())",
    ):
        with subtests.test(statement=statement):
            assert _check(f"import sys\nfrom unittest.mock import Mock, patch\n{statement}\n") == []


def test_mock_bootstrap_tracks_presence_by_full_module_name() -> None:
    diagnostics = _check("""
        "Module docstring."
        import sdk.client
        import sys
        from unittest.mock import Mock
        sys.modules.setdefault("sdk.other", Mock())
        sys.modules.setdefault("sdk.other", Mock())
        sys.modules.pop("sdk.client", None)
        sys.modules.setdefault("sdk.client", Mock())
    """)
    assert [item.line for item in diagnostics] == [6, 9]
