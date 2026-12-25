from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze, main
from sarj_python_lint.rules.no_discarded_validation_result import NoDiscardedValidationResult


_VALIDATOR = "def checked_count(raw: str) -> int:\n    if not raw:\n        raise ValueError('empty count')\n    return int(raw)\n"
_CLASS_CELL_VALIDATOR = "def __class__(invalid: bool = True) -> int:\n    if invalid:\n        raise ValueError('global helper must not run')\n    return 1\n"
_CASES = (
    EvaluationCase(
        "discarded-replacement", Language.PYTHON, _VALIDATOR + "checked_count('2')\n", ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "validation-before-write",
        Language.PYTHON,
        _VALIDATOR + "def save(raw):\n    checked_count(raw)\n    persist(raw)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "nested-scope",
        Language.PYTHON,
        "def save(raw):\n"
        + "\n".join("    " + line for line in _VALIDATOR.splitlines())
        + "\n    checked_count(raw)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "async-result",
        Language.PYTHON,
        _VALIDATOR.replace("def checked_count", "async def checked_count")
        + "async def save(raw):\n    await checked_count(raw)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "quoted-annotation",
        Language.PYTHON,
        _VALIDATOR.replace("-> int", "-> 'int'") + "checked_count('2')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "stable-local-callable-alias",
        Language.PYTHON,
        _VALIDATOR + "convert = checked_count\nconvert('2')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "captured-local-callable-alias",
        Language.PYTHON,
        _VALIDATOR + "def save(raw):\n    convert = checked_count\n    convert(raw)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "bounded-callable-alias-chain",
        Language.PYTHON,
        _VALIDATOR + "convert = checked_count\nvalidate = convert\nvalidate('2')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "rebound-callable-alias",
        Language.PYTHON,
        _VALIDATOR + "convert = checked_count\nconvert = command\nconvert('2')\n",
    ),
    EvaluationCase(
        "aliased-command-keeps-its-void-contract",
        Language.PYTHON,
        "def require_count(raw: str) -> None:\n    if not raw:\n        raise ValueError('empty count')\nconvert = require_count\nconvert('2')\n",
    ),
    EvaluationCase(
        "cyclic-callable-aliases",
        Language.PYTHON,
        "convert = validate\nvalidate = convert\nconvert('2')\n",
    ),
    EvaluationCase(
        "conditional-callable-alias-is-uncertain",
        Language.PYTHON,
        _VALIDATOR + "if enabled:\n    convert = checked_count\nconvert('2')\n",
    ),
    EvaluationCase(
        "global-write-invalidates-a-callable-alias",
        Language.PYTHON,
        _VALIDATOR
        + "convert = checked_count\ndef reset():\n    global convert\n    convert = command\nreset()\nconvert('2')\n",
    ),
    EvaluationCase("assigned-result", Language.PYTHON, _VALIDATOR + "count = checked_count('2')\n"),
    EvaluationCase("returned-result", Language.PYTHON, _VALIDATOR + "def save(raw):\n    return checked_count(raw)\n"),
    EvaluationCase("passed-result", Language.PYTHON, _VALIDATOR + "persist(checked_count('2'))\n"),
    EvaluationCase("branch-condition", Language.PYTHON, _VALIDATOR + "if checked_count('2'):\n    persist()\n"),
    EvaluationCase(
        "explicit-command",
        Language.PYTHON,
        "def require_count(raw: str) -> None:\n    if not raw:\n        raise ValueError('empty count')\nrequire_count('2')\n",
    ),
    EvaluationCase("unknown-contract", Language.PYTHON, _VALIDATOR.replace(" -> int", "") + "checked_count('2')\n"),
    EvaluationCase(
        "optional-result", Language.PYTHON, _VALIDATOR.replace("-> int", "-> int | None") + "checked_count('2')\n"
    ),
    EvaluationCase("never-result", Language.PYTHON, _VALIDATOR.replace("-> int", "-> Never") + "checked_count('2')\n"),
    EvaluationCase("any-result", Language.PYTHON, _VALIDATOR.replace("-> int", "-> Any") + "checked_count('2')\n"),
    EvaluationCase("decorated-contract", Language.PYTHON, "@external_contract\n" + _VALIDATOR + "checked_count('2')\n"),
    EvaluationCase(
        "shadowed-parameter", Language.PYTHON, _VALIDATOR + "def save(checked_count):\n    checked_count('2')\n"
    ),
    EvaluationCase("rebound-function", Language.PYTHON, _VALIDATOR + "checked_count = command\nchecked_count('2')\n"),
    EvaluationCase("unresolved-call", Language.PYTHON, "from external import checked_count\nchecked_count('2')\n"),
    EvaluationCase("unknown-method", Language.PYTHON, "def save(parser):\n    parser.checked_count('2')\n"),
    EvaluationCase(
        "class-namespace-is-not-a-method-closure",
        Language.PYTHON,
        "def checked_count(raw: str) -> None:\n    pass\nclass Parser:\n"
        + "\n".join("    " + line for line in _VALIDATOR.splitlines())
        + "\n    def save(self):\n        checked_count('2')\n",
    ),
    EvaluationCase(
        "module-helper-is-not-hidden-by-a-class-member",
        Language.PYTHON,
        _VALIDATOR
        + "class Parser:\n    def checked_count(self, raw: str) -> None:\n        pass\n    def save(self, raw: str) -> None:\n        checked_count(raw)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "captured-helper-is-not-hidden-by-a-class-member",
        Language.PYTHON,
        "def factory(raw):\n"
        + "\n".join("    " + line for line in _VALIDATOR.splitlines())
        + "\n    class Parser:\n        checked_count = None\n        def save(self):\n            checked_count(raw)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "class-body-keeps-its-own-namespace",
        Language.PYTHON,
        _VALIDATOR + "class Parser:\n    def checked_count(raw: str) -> None:\n        pass\n    checked_count('')\n",
    ),
    EvaluationCase(
        "eager-class-lookup-can-fall-back-before-a-local-write",
        Language.PYTHON,
        "import pytest\n"
        + _VALIDATOR
        + "class TestCounts:\n    with pytest.raises(ValueError):\n        checked_count('')\n    pytest = None\n",
    ),
    EvaluationCase(
        "prepared-class-namespace-controls-the-callee",
        Language.PYTHON,
        _VALIDATOR
        + "def require_count(raw: str) -> None:\n    pass\nclass Meta(type):\n    @classmethod\n    def __prepare__(cls, name, bases):\n        return {'checked_count': require_count}\nclass Parser(metaclass=Meta):\n    checked_count('')\n",
    ),
    EvaluationCase(
        "global-directive-selects-the-module-helper",
        Language.PYTHON,
        _VALIDATOR
        + "def factory():\n    def checked_count(raw: str) -> None:\n        pass\n    def save(raw):\n        global checked_count\n        checked_count(raw)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "global-command-is-not-a-captured-converter",
        Language.PYTHON,
        "def checked_count(raw: str) -> None:\n    pass\ndef factory():\n"
        + "\n".join("    " + line for line in _VALIDATOR.splitlines())
        + "\n    def save(raw):\n        global checked_count\n        checked_count(raw)\n",
    ),
    EvaluationCase(
        "readonly-nonlocal-helper",
        Language.PYTHON,
        "def factory():\n"
        + "\n".join("    " + line for line in _VALIDATOR.splitlines())
        + "\n    def save(raw):\n        nonlocal checked_count\n        checked_count(raw)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "nonlocal-write-invalidates-the-helper",
        Language.PYTHON,
        "def factory():\n"
        + "\n".join("    " + line for line in _VALIDATOR.splitlines())
        + "\n    def require_count(raw: str) -> None:\n        pass\n    def save(raw):\n        nonlocal checked_count\n        checked_count = require_count\n        checked_count(raw)\n",
    ),
    EvaluationCase(
        "global-write-invalidates-the-helper",
        Language.PYTHON,
        _VALIDATOR
        + "def require_count(raw: str) -> None:\n    pass\ndef reset():\n    global checked_count\n    checked_count = require_count\nreset()\nchecked_count('')\n",
    ),
    EvaluationCase(
        "compiler-class-cell-is-not-the-global-function",
        Language.PYTHON,
        _CLASS_CELL_VALIDATOR + "class Parser:\n    def save(self):\n        __class__()\nParser().save()\n",
    ),
    EvaluationCase(
        "ordinary-global-function-named-class-cell",
        Language.PYTHON,
        _CLASS_CELL_VALIDATOR + "__class__(False)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "implicit-class-cell-is-not-an-enclosing-helper",
        Language.PYTHON,
        "def factory():\n"
        + "\n".join("    " + line for line in _CLASS_CELL_VALIDATOR.splitlines())
        + "\n    class Parser:\n        def save(self):\n            __class__()\n    return Parser\nfactory()().save()\n",
    ),
    EvaluationCase(
        "ordinary-enclosing-function-named-class-cell",
        Language.PYTHON,
        "def factory():\n"
        + "\n".join("    " + line for line in _CLASS_CELL_VALIDATOR.splitlines())
        + "\n    def save():\n        __class__(False)\n    return save\nfactory()()\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "decorated-caller-keeps-its-function-scope",
        Language.PYTHON,
        "from functools import cache\n" + _VALIDATOR + "@cache\ndef save(raw: str) -> None:\n    checked_count(raw)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "invalid-global-declaration-order",
        Language.PYTHON,
        _VALIDATOR + "def save(raw):\n    checked_count(raw)\n    global checked_count\n",
    ),
    EvaluationCase(
        "plain-conversion",
        Language.PYTHON,
        "def checked_count(raw: str) -> int:\n    return int(raw)\nchecked_count('2')\n",
    ),
    EvaluationCase(
        "explicit-write-contract",
        Language.PYTHON,
        _VALIDATOR.replace("    return int(raw)", "    persist(raw)\n    return int(raw)") + "checked_count('2')\n",
    ),
    EvaluationCase(
        "shared-mutation",
        Language.PYTHON,
        _VALIDATOR.replace("    return int(raw)", "    state.value = raw\n    return int(raw)")
        + "checked_count('2')\n",
    ),
    EvaluationCase(
        "generator-contract",
        Language.PYTHON,
        _VALIDATOR.replace("    return int(raw)", "    yield int(raw)") + "checked_count('2')\n",
    ),
    EvaluationCase(
        "nested-return-is-not-owner-return",
        Language.PYTHON,
        "def checked_count(raw: str) -> int:\n    def nested():\n        raise ValueError('nested')\n        return 1\nchecked_count('2')\n",
    ),
    EvaluationCase(
        "unawaited-coroutine",
        Language.PYTHON,
        _VALIDATOR.replace("def checked_count", "async def checked_count") + "checked_count('2')\n",
    ),
    EvaluationCase(
        "exception-assertion",
        Language.PYTHON,
        "import pytest as testing\n"
        + _VALIDATOR
        + "def test_empty():\n    with testing.raises(ValueError):\n        checked_count('')\n",
    ),
    EvaluationCase(
        "unittest-owned-assertion-method",
        Language.PYTHON,
        "import unittest\n"
        + _VALIDATOR
        + "class TestCounts(unittest.TestCase):\n    def test_empty(self):\n        with self.assertRaises(ValueError):\n            checked_count('')\n",
    ),
    EvaluationCase(
        "unittest-constructed-assertion-receiver",
        Language.PYTHON,
        "from unittest import TestCase\n"
        + _VALIDATOR
        + "with TestCase().assertRaisesRegex(ValueError, 'empty'):\n    checked_count('')\n",
    ),
    EvaluationCase(
        "unittest-bound-assertion-receiver",
        Language.PYTHON,
        "from unittest import TestCase\n"
        + _VALIDATOR
        + "case = TestCase()\nwith case.assertRaises(ValueError):\n    checked_count('')\n",
    ),
    EvaluationCase(
        "unknown-assertion-receiver-keeps-the-converter-diagnostic",
        Language.PYTHON,
        _VALIDATOR + "def save(case):\n    with case.assertRaises(ValueError):\n        checked_count('2')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "overridden-unittest-assertion-is-not-assumed",
        Language.PYTHON,
        "from unittest import TestCase\n"
        + _VALIDATOR
        + "class Writer(TestCase):\n    assertRaises = command\n    def save(self):\n        with self.assertRaises(ValueError):\n            checked_count('2')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "unittest-instance-assertion-write-is-not-assumed",
        Language.PYTHON,
        "from unittest import TestCase\n"
        + _VALIDATOR
        + "case = TestCase()\ncase.assertRaises = command\nwith case.assertRaises(ValueError):\n    checked_count('2')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "unittest-setup-assertion-write-is-not-assumed",
        Language.PYTHON,
        "from unittest import TestCase\n"
        + _VALIDATOR
        + "class Writer(TestCase):\n    def setUp(self):\n        self.assertRaises = command\n    def save(self):\n        with self.assertRaises(ValueError):\n            checked_count('2')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "unittest-class-assertion-write-is-not-assumed",
        Language.PYTHON,
        "from unittest import TestCase\n"
        + _VALIDATOR
        + "class Writer(TestCase):\n    def save(self):\n        with self.assertRaises(ValueError):\n            checked_count('2')\nWriter.assertRaises = command\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "unrelated-unittest-instance-field-keeps-the-assertion",
        Language.PYTHON,
        "from unittest import TestCase\n"
        + _VALIDATOR
        + "case = TestCase()\ncase.flag = True\nwith case.assertRaises(ValueError):\n    checked_count('')\n",
    ),
    EvaluationCase(
        "method-exception-owner-skips-class-namespace",
        Language.PYTHON,
        "import pytest\n"
        + _VALIDATOR
        + "class TestCounts:\n    pytest = None\n    def test_empty(self):\n        with pytest.raises(ValueError):\n            checked_count('')\n",
    ),
    EvaluationCase(
        "local-exception-owner-is-resolved",
        Language.PYTHON,
        _VALIDATOR
        + "def test_empty():\n    from pytest import raises as expect\n    with expect(ValueError):\n        checked_count('')\n",
    ),
    EvaluationCase(
        "replaced-exception-owner-is-not-an-assertion",
        Language.PYTHON,
        "import pytest\n"
        + _VALIDATOR
        + "pytest.raises = command\nwith pytest.raises(ValueError):\n    checked_count('2')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "exception-assertion-encloses-class-body",
        Language.PYTHON,
        "import pytest\n"
        + _VALIDATOR
        + "with pytest.raises(ValueError):\n    class Invalid:\n        checked_count('')\n",
    ),
    EvaluationCase(
        "exception-assertion-does-not-enclose-deferred-method-body",
        Language.PYTHON,
        "import pytest\n"
        + _VALIDATOR
        + "with pytest.raises(ValueError):\n    class Parser:\n        def save(self):\n            checked_count('2')\n    raise ValueError('configuration')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "shadowed-exception-helper",
        Language.PYTHON,
        "import pytest\n"
        + _VALIDATOR
        + "def save(pytest):\n    with pytest.raises(ValueError):\n        checked_count('2')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "dynamic-namespace", Language.PYTHON, _VALIDATOR + "globals()['checked_count'] = command\nchecked_count('2')\n"
    ),
    EvaluationCase("malformed-source", Language.PYTHON, "def checked_count(:\n"),
)


@pytest.mark.parametrize("case", _CASES, ids=[case.case_id for case in _CASES])
def test_labeled_validation_cases(case: EvaluationCase) -> None:
    findings = NoDiscardedValidationResult().check(Path("app/counts.py"), case.source)
    assert len(findings) == int(case.expected is ExpectedOutcome.MATCH)


def test_documented_examples() -> None:
    verify_native_rule(NoDiscardedValidationResult, analyze)


@pytest.mark.parametrize(
    "imports",
    ["from counts import checked_count", "from counts import checked_count as validate", "import counts as values"],
)
def test_imported_validator_result_is_observed_without_importing_application_code(tmp_path: Path, imports: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    (tmp_path / "counts.py").write_text("raise RuntimeError('do not execute application modules')\n" + _VALIDATOR)
    call = (
        "validate"
        if " as validate" in imports
        else "values.checked_count"
        if "import counts" in imports
        else "checked_count"
    )
    target = tmp_path / "store.py"
    target.write_text(f"{imports}\ndef save(raw):\n    {call}(raw)\n    persist(raw)\n")
    [finding] = analyze([NoDiscardedValidationResult.id], [target])
    assert (finding.code, finding.line, finding.col, finding.severity.value) == ("SARJ519", 3, 5, "error")


def test_reexported_validator_and_relative_import(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("from .counts import checked_count\n")
    (package / "counts.py").write_text(_VALIDATOR)
    target = package / "store.py"
    target.write_text("from . import checked_count\nchecked_count('2')\n")
    assert len(analyze([NoDiscardedValidationResult.id], [target])) == 1


@pytest.mark.parametrize(
    "caller",
    [
        "import counts as values\nclass Parser:\n    values = None\n    def save(self):\n        values.checked_count('2')\n",
        "def save():\n    from counts import checked_count\n    checked_count('2')\n",
    ],
    ids=["method-global-import", "function-local-import"],
)
def test_runtime_import_binding_selects_the_provider(tmp_path: Path, caller: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    (tmp_path / "counts.py").write_text(_VALIDATOR)
    target = tmp_path / "store.py"
    target.write_text(caller)
    assert len(analyze([NoDiscardedValidationResult.id], [target])) == 1


@pytest.mark.parametrize(
    "replacement",
    [
        "checked_count = command\n",
        "from external import checked_count\n",
        "def checked_count(raw) -> None:\n    pass\n",
        "def reset():\n    global checked_count\n    checked_count = command\nreset()\n",
    ],
)
def test_rebound_imported_contract_is_not_guessed(tmp_path: Path, replacement: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    (tmp_path / "counts.py").write_text(_VALIDATOR + replacement)
    target = tmp_path / "store.py"
    target.write_text("from counts import checked_count\nchecked_count('2')\n")
    assert analyze([NoDiscardedValidationResult.id], [target]) == []


def test_reexport_reassignment_is_not_a_stable_contract(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    (tmp_path / "counts.py").write_text(_VALIDATOR)
    (tmp_path / "exports.py").write_text(
        "from counts import checked_count\n"
        "def require_count(raw: str) -> None:\n    pass\n"
        "def reset():\n    global checked_count\n    checked_count = require_count\n"
        "reset()\n"
    )
    target = tmp_path / "store.py"
    target.write_text("from exports import checked_count\nchecked_count('2')\n")
    assert analyze([NoDiscardedValidationResult.id], [target]) == []


@pytest.mark.parametrize(
    ("imports", "operation", "expected"),
    [
        ("import counts as first\nimport counts as second\n", "second.checked_count = require_count\n", 0),
        ("import counts as first\nimport counts as second\n", "configure(second)\n", 0),
        ("import counts as first\nimport other as second\n", "second.checked_count = require_count\n", 1),
    ],
    ids=["same-provider-write", "same-provider-escape", "unrelated-provider-write"],
)
def test_module_aliases_share_provider_identity(tmp_path: Path, imports: str, operation: str, expected: int) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    (tmp_path / "counts.py").write_text(_VALIDATOR)
    (tmp_path / "other.py").write_text(_VALIDATOR)
    target = tmp_path / "store.py"
    target.write_text(
        imports
        + "def require_count(raw: str) -> None:\n    pass\n"
        + "def configure(namespace):\n    namespace.checked_count = require_count\n"
        + operation
        + "first.checked_count('2')\n"
    )
    assert len(analyze([NoDiscardedValidationResult.id], [target])) == expected


def test_relative_and_absolute_aliases_share_provider_identity(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "counts.py").write_text(_VALIDATOR)
    target = package / "store.py"
    target.write_text(
        "from . import counts as first\nimport app.counts as second\n"
        "def require_count(raw: str) -> None:\n    pass\n"
        "second.checked_count = require_count\nfirst.checked_count('2')\n"
    )
    assert analyze([NoDiscardedValidationResult.id], [target]) == []


def test_self_module_alias_can_replace_a_local_definition(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    target = tmp_path / "store.py"
    target.write_text(
        _VALIDATOR
        + "import store as module\n"
        + "def require_count(raw: str) -> None:\n    pass\n"
        + "module.checked_count = require_count\nchecked_count('2')\n"
    )
    assert analyze([NoDiscardedValidationResult.id], [target]) == []


def test_reexport_provider_namespace_write_is_not_ignored(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    (tmp_path / "counts.py").write_text(_VALIDATOR)
    (tmp_path / "exports.py").write_text(
        "import counts as namespace\n"
        "def require_count(raw: str) -> None:\n    pass\n"
        "namespace.checked_count = require_count\nfrom counts import checked_count\n"
    )
    target = tmp_path / "store.py"
    target.write_text("from exports import checked_count\nchecked_count('2')\n")
    assert analyze([NoDiscardedValidationResult.id], [target]) == []


def test_exact_suppression_and_generated_sources() -> None:
    rule = NoDiscardedValidationResult()
    source = _VALIDATOR + "checked_count('2')  # sarj-noqa: SARJ519 — exercise the exception-only compatibility API\n"
    assert rule.check(Path("app/counts.py"), source) == []
    assert rule.check(Path("generated/counts.py"), _CASES[0].source) == []


@pytest.mark.parametrize(
    ("case_id", "expected_exit"),
    [("discarded-replacement", 1), ("passed-result", 0), ("explicit-command", 0)],
)
def test_blocking_cli_contract(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], case_id: str, expected_exit: int
) -> None:
    target = tmp_path / "counts.py"
    target.write_text(next(case.source for case in _CASES if case.case_id == case_id))
    assert main(["check", "--rule", NoDiscardedValidationResult.id, str(target)]) == expected_exit
    output = capsys.readouterr().out
    assert ("SARJ519" in output) == bool(expected_exit)
    assert "warning:" not in output


@pytest.mark.parametrize(
    ("imports", "patching"),
    [
        (
            "from unittest.mock import patch\n",
            "with patch('counts.checked_count', return_value=None):\n    counts.checked_count('2')\n",
        ),
        (
            "from unittest import mock\n",
            "@mock.patch('counts.checked_count', return_value=None)\ndef test_command(replacement):\n    counts.checked_count('2')\n",
        ),
        (
            "from unittest.mock import patch as replace\n",
            "with replace.multiple('counts', checked_count=command):\n    counts.checked_count('2')\n",
        ),
        (
            "from unittest.mock import patch\n",
            "with patch.dict('sys.modules', counts=replacement):\n    counts.checked_count('2')\n",
        ),
    ],
    ids=["patch-context", "patch-decorator", "patch-multiple", "patch-module-table"],
)
def test_mock_patch_invalidates_static_provider_contract(tmp_path: Path, imports: str, patching: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    (tmp_path / "counts.py").write_text(_VALIDATOR)
    target = tmp_path / "store.py"
    target.write_text(f"import counts\n{imports}{patching}")
    assert analyze([NoDiscardedValidationResult.id], [target]) == []


def test_a_local_patch_name_does_not_disable_validator_checks(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    (tmp_path / "counts.py").write_text(_VALIDATOR)
    target = tmp_path / "store.py"
    target.write_text("import counts\ndef patch(raw):\n    return raw\npatch('unrelated')\ncounts.checked_count('2')\n")
    assert len(analyze([NoDiscardedValidationResult.id], [target])) == 1


def test_provider_mock_patching_invalidates_reexport_contract(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    (tmp_path / "counts.py").write_text(
        f"from unittest.mock import patch\n{_VALIDATOR}patch('counts.checked_count', return_value=None).start()\n"
    )
    (tmp_path / "public.py").write_text("from counts import checked_count\n")
    target = tmp_path / "store.py"
    target.write_text("from public import checked_count\nchecked_count('2')\n")
    assert analyze([NoDiscardedValidationResult.id], [target]) == []


@pytest.mark.parametrize(
    ("declarations", "annotation"),
    [
        ("type NoValue = None\n", "NoValue"),
        ("from typing import TypeAlias\nNoValue: TypeAlias = None\n", "NoValue"),
        ("from typing import Optional as Maybe\n", "Maybe[int]"),
        ("from typing import Any as Payload\n", "Payload"),
        ("", "object"),
    ],
    ids=["pep695-none-alias", "pep613-none-alias", "optional-import-alias", "any-import-alias", "object-contract"],
)
def test_return_contract_can_include_none(declarations: str, annotation: str) -> None:
    source = (
        f"{declarations}def record(raw: str) -> None:\n    pass\n"
        f"def require(raw: str) -> {annotation}:\n"
        "    if not raw:\n        raise ValueError('empty')\n"
        "    return record(raw)\nrequire('2')\n"
    )
    assert NoDiscardedValidationResult().check(Path("app/counts.py"), source) == []


@pytest.mark.parametrize(
    ("declarations", "annotation", "result"),
    [
        ("", "list[int | None]", "[int(raw), None]"),
        ("from typing import Any\n", "list[Any]", "[int(raw)]"),
        ("from typing import Annotated\n", "Annotated[int, None]", "int(raw)"),
        ("type Checked = int\n", "Checked", "int(raw)"),
        ("class Optional:\n    pass\n", "Optional", "Optional()"),
    ],
    ids=[
        "nullable-container-elements",
        "opaque-container-elements",
        "annotation-metadata",
        "value-alias",
        "local-optional-class",
    ],
)
def test_non_none_return_value_is_distinct_from_nested_annotation_metadata(
    declarations: str, annotation: str, result: str
) -> None:
    source = (
        f"{declarations}def checked(raw: str) -> {annotation}:\n"
        "    if not raw:\n        raise ValueError('empty')\n"
        f"    return {result}\nchecked('2')\n"
    )
    assert len(NoDiscardedValidationResult().check(Path("app/counts.py"), source)) == 1


def test_imported_none_return_alias_is_resolved_from_source(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    (tmp_path / "contracts.py").write_text("type NoValue = None\n")
    target = tmp_path / "store.py"
    target.write_text(
        "from contracts import NoValue\ndef record(raw: str) -> None:\n    pass\n"
        "def require(raw: str) -> NoValue:\n    if not raw:\n        raise ValueError('empty')\n"
        "    return record(raw)\nrequire('2')\n"
    )
    assert analyze([NoDiscardedValidationResult.id], [target]) == []


@pytest.mark.parametrize(
    ("declarations", "annotation"),
    [
        ("type Checked[T] = T\n", "Checked[int]"),
        ("type First = Second\ntype Second = First\n", "First"),
        ("from typing import Protocol\nclass Result(Protocol):\n    pass\n", "Result"),
        ("from typing import Annotated, Optional\n", "Annotated[Optional[int], 'checked']"),
        ("from typing import Union\n", "Union[int, None]"),
    ],
    ids=["generic-alias", "cyclic-alias", "empty-protocol", "annotated-nullable", "union-nullable"],
)
def test_opaque_and_nullable_annotation_boundaries(declarations: str, annotation: str) -> None:
    source = declarations + _VALIDATOR.replace("-> int", f"-> {annotation}") + "checked_count('2')\n"
    assert NoDiscardedValidationResult().check(Path("app/counts.py"), source) == []


def test_return_annotation_uses_definition_scope_instead_of_function_locals() -> None:
    source = _VALIDATOR.replace("checked_count(raw: str)", "checked_count(raw: str, int=command)")
    source = source.replace("return int(raw)", "return 1")
    source += "checked_count('2')\n"
    assert len(NoDiscardedValidationResult().check(Path("app/counts.py"), source)) == 1


def test_return_annotation_type_parameter_shadows_builtin() -> None:
    source = _VALIDATOR.replace("def checked_count(", "def checked_count[int](") + "checked_count('2')\n"
    assert NoDiscardedValidationResult().check(Path("app/counts.py"), source) == []


def test_nested_definition_uses_enclosing_type_alias() -> None:
    source = (
        "def save(raw):\n    type Checked = int\n"
        "    def checked_count(raw: str) -> Checked:\n"
        "        if not raw:\n            raise ValueError('empty')\n"
        "        return int(raw)\n    checked_count(raw)\n"
    )
    assert len(NoDiscardedValidationResult().check(Path("app/counts.py"), source)) == 1


def test_opaque_returned_operations_do_not_prove_validation(subtests: pytest.Subtests) -> None:
    for case, returned in [
        ("native-command", "values.pop()"),
        ("io-acknowledgement", "sink.write(raw)"),
        ("opaque-function", "register(raw)"),
        ("nested-command", "int(values.pop())"),
        ("descriptor", "values.count"),
        ("subscription", "values[0]"),
        ("conditional-descriptor", "values.count if raw else 0"),
        ("boolean-subscription", "values[0] or 0"),
    ]:
        with subtests.test(case):
            source = _VALIDATOR.replace("return int(raw)", f"return {returned}") + "checked_count('2')\n"
            assert NoDiscardedValidationResult().check(Path("app/counts.py"), source) == []


@pytest.mark.parametrize(
    ("declarations", "returned", "expected_count"),
    [
        ("convert = int\n", "convert(raw)", 1),
        ("class Count: pass\n", "Count(raw)", 1),
        ("class Count: pass\nconvert = Count\n", "convert(raw)", 1),
        ("def int(value):\n    return command(value)\n", "int(raw)", 0),
    ],
    ids=["builtin-alias", "nominal-construction", "nominal-alias", "shadowed-conversion"],
)
def test_returned_construction_uses_source_bindings(declarations: str, returned: str, expected_count: int) -> None:
    source = declarations + _VALIDATOR.replace("return int(raw)", f"return {returned}") + "checked_count('2')\n"
    assert len(NoDiscardedValidationResult().check(Path("app/counts.py"), source)) == expected_count


def test_function_local_callee_is_distinct_from_the_return_annotation() -> None:
    source = _VALIDATOR.replace("checked_count(raw: str)", "checked_count(raw: str, int=command)")
    source += "checked_count('2')\n"
    assert NoDiscardedValidationResult().check(Path("app/counts.py"), source) == []


_FLAG_MESSAGE = "This predicate's bool result is discarded, so the call checks nothing; act on the returned flag or delete the call."
_FLAG = "def signature_matches(body: bytes) -> bool:\n    return bool(body)\n"
_FLAG_METHOD = (
    "from typing import final\n"
    "@final\n"
    "class Webhook:\n"
    "    def signature_matches(self, body: bytes) -> bool:\n"
    "        return bool(body)\n"
    "    def accept(self, body: bytes) -> bytes:\n"
    "        self.signature_matches(body)\n"
    "        return body\n"
)
_FLAG_BASE_METHOD = _FLAG_METHOD.replace("@final\n", "")
_FLAG_CASES = (
    EvaluationCase("discarded-flag", Language.PYTHON, _FLAG + "signature_matches(b'')\n", ExpectedOutcome.MATCH),
    EvaluationCase(
        "discarded-flag-in-function",
        Language.PYTHON,
        _FLAG + "def accept(body):\n    signature_matches(body)\n    return body\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "awaited-async-flag",
        Language.PYTHON,
        "async " + _FLAG + "async def accept(body):\n    await signature_matches(body)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "quoted-flag",
        Language.PYTHON,
        _FLAG.replace("-> bool", "-> 'bool'") + "signature_matches(b'')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "type-guard",
        Language.PYTHON,
        "from typing import TypeGuard\n" + _FLAG.replace("-> bool", "-> TypeGuard[bytes]") + "signature_matches(b'')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "type-is",
        Language.PYTHON,
        "import typing_extensions\n"
        + _FLAG.replace("-> bool", "-> typing_extensions.TypeIs[bytes]")
        + "signature_matches(b'')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "suppressed-exception-does-not-consume-the-flag",
        Language.PYTHON,
        "import contextlib\n" + _FLAG + "with contextlib.suppress(ValueError):\n    signature_matches(b'')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("self-method", Language.PYTHON, _FLAG_METHOD, ExpectedOutcome.MATCH),
    EvaluationCase(
        "awaited-self-method",
        Language.PYTHON,
        _FLAG_METHOD.replace("    def ", "    async def ").replace("self.signature", "await self.signature"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "self-method-from-a-nested-function",
        Language.PYTHON,
        _FLAG_METHOD.replace(
            "        self.signature_matches(body)\n",
            "        def check() -> None:\n            self.signature_matches(body)\n        check()\n",
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "class-method",
        Language.PYTHON,
        _FLAG_METHOD.replace("    def ", "    @classmethod\n    def ").replace("self", "cls"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "static-method",
        Language.PYTHON,
        _FLAG_METHOD.replace("    def signature_matches(self, ", "    @staticmethod\n    def signature_matches("),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "override-method",
        Language.PYTHON,
        "from typing import override\n" + _FLAG_METHOD.replace("    def signature", "    @override\n    def signature"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "abstract-method",
        Language.PYTHON,
        "import abc\n" + _FLAG_METHOD.replace("    def signature", "    @abc.abstractmethod\n    def signature"),
    ),
    EvaluationCase(
        "cached-flag",
        Language.PYTHON,
        "from functools import cache\n@cache\n" + _FLAG + "signature_matches(b'')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "called-cache-flag",
        Language.PYTHON,
        "import functools\n@functools.lru_cache(maxsize=8)\n" + _FLAG + "signature_matches(b'')\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "called-unknown-decorator",
        Language.PYTHON,
        "import functools\n@functools.wraps(print)\n" + _FLAG + "signature_matches(b'')\n",
    ),
    EvaluationCase(
        "locally-defined-cache-decorator",
        Language.PYTHON,
        "def cache(function):\n    return print\n@cache\n" + _FLAG + "signature_matches(b'')\n",
    ),
    EvaluationCase(
        "method-inherited-from-a-same-file-base",
        Language.PYTHON,
        _FLAG_BASE_METHOD.replace("    def accept", "@final\nclass Child(Webhook):\n    def accept"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "method-inherited-through-two-same-file-bases",
        Language.PYTHON,
        _FLAG_BASE_METHOD.replace(
            "    def accept", "class Middle(Webhook):\n    pass\n@final\nclass Child(Middle):\n    def accept"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "method-inherited-with-a-second-base",
        Language.PYTHON,
        _FLAG_BASE_METHOD.replace("    def accept", "@final\nclass Child(Webhook, Mixin):\n    def accept"),
    ),
    EvaluationCase(
        "method-inherited-from-an-imported-base",
        Language.PYTHON,
        "from typing import final\nfrom external import Webhook\n@final\nclass Child(Webhook):\n    def accept(self, body):\n        self.signature_matches(body)\n",
    ),
    EvaluationCase(
        "subclass-redefines-the-method-as-a-command",
        Language.PYTHON,
        _FLAG_BASE_METHOD.replace(
            "    def accept",
            "@final\nclass Child(Webhook):\n    def signature_matches(self, body: bytes) -> None:\n        pass\n    def accept",
        ),
    ),
    EvaluationCase("flag-branch", Language.PYTHON, _FLAG + "if signature_matches(b''):\n    persist()\n"),
    EvaluationCase("flag-assignment", Language.PYTHON, _FLAG + "valid = signature_matches(b'')\n"),
    EvaluationCase("flag-explicit-discard", Language.PYTHON, _FLAG + "_ = signature_matches(b'')\n"),
    EvaluationCase("flag-return", Language.PYTHON, _FLAG + "def accept(body):\n    return signature_matches(body)\n"),
    EvaluationCase("flag-assert", Language.PYTHON, _FLAG + "assert signature_matches(b'')\n"),
    EvaluationCase("flag-argument", Language.PYTHON, _FLAG + "persist(signature_matches(b''))\n"),
    EvaluationCase("flag-boolean-operand", Language.PYTHON, _FLAG + "signature_matches(b'') or reject()\n"),
    EvaluationCase("none-command", Language.PYTHON, _FLAG.replace("-> bool", "-> None") + "signature_matches(b'')\n"),
    EvaluationCase(
        "optional-flag", Language.PYTHON, _FLAG.replace("-> bool", "-> bool | None") + "signature_matches(b'')\n"
    ),
    EvaluationCase("integer-result", Language.PYTHON, _FLAG.replace("-> bool", "-> int") + "signature_matches(b'')\n"),
    EvaluationCase("unannotated-result", Language.PYTHON, _FLAG.replace(" -> bool", "") + "signature_matches(b'')\n"),
    EvaluationCase("shadowed-bool", Language.PYTHON, "class bool:\n    pass\n" + _FLAG + "signature_matches(b'')\n"),
    EvaluationCase(
        "unresolved-flag", Language.PYTHON, "from external import signature_matches\nsignature_matches(b'')\n"
    ),
    EvaluationCase("decorated-flag", Language.PYTHON, "@external_contract\n" + _FLAG + "signature_matches(b'')\n"),
    EvaluationCase("non-final-class-method", Language.PYTHON, _FLAG_BASE_METHOD),
    EvaluationCase(
        "unknown-call-flag",
        Language.PYTHON,
        _FLAG.replace("bool(body)", "verify(body)") + "signature_matches(b'')\n",
    ),
    EvaluationCase(
        "mutating-method-flag",
        Language.PYTHON,
        _FLAG.replace("bool(body)", "bool(body.pop())") + "signature_matches(b'')\n",
    ),
    EvaluationCase(
        "command-flag",
        Language.PYTHON,
        _FLAG.replace("    return", "    print(body)\n    return") + "signature_matches(b'')\n",
    ),
    EvaluationCase(
        "awaiting-flag",
        Language.PYTHON,
        "async "
        + _FLAG.replace("bool(body)", "await verify(body)")
        + "async def accept(body):\n    await signature_matches(body)\n",
    ),
    EvaluationCase(
        "caught-failure-flag",
        Language.PYTHON,
        _FLAG.replace(
            "    return bool(body)", "    try:\n        return bool(body)\n    except ValueError:\n        return False"
        )
        + "signature_matches(b'')\n",
    ),
    EvaluationCase(
        "unawaited-async-flag",
        Language.PYTHON,
        "async " + _FLAG + "async def accept(body):\n    signature_matches(body)\n",
    ),
    EvaluationCase(
        "expected-exception",
        Language.PYTHON,
        "import pytest\n" + _FLAG + "with pytest.raises(ValueError):\n    signature_matches(b'')\n",
    ),
    EvaluationCase("unknown-receiver", Language.PYTHON, _FLAG_METHOD.replace("self.signature", "other.signature")),
    EvaluationCase(
        "decorated-method",
        Language.PYTHON,
        _FLAG_METHOD.replace("    def signature", "    @external_contract\n    def signature"),
    ),
    EvaluationCase(
        "redefined-method",
        Language.PYTHON,
        _FLAG_METHOD + "    def signature_matches(self, body: bytes) -> None:\n        pass\n",
    ),
    EvaluationCase(
        "replaced-instance-method",
        Language.PYTHON,
        _FLAG_METHOD + "    def stub(self) -> None:\n        self.signature_matches = print\n",
    ),
    EvaluationCase(
        "static-caller-has-no-receiver",
        Language.PYTHON,
        _FLAG_METHOD.replace("    def accept", "    @staticmethod\n    def accept"),
    ),
    EvaluationCase(
        "dynamic-attribute-lookup",
        Language.PYTHON,
        _FLAG_METHOD + "    def __getattribute__(self, name: str) -> object:\n        return print\n",
    ),
    EvaluationCase("method-with-none-result", Language.PYTHON, _FLAG_METHOD.replace("-> bool", "-> None")),
    EvaluationCase(
        "mock-patching-invalidates-the-flag-contract",
        Language.PYTHON,
        "from unittest.mock import patch\n"
        + _FLAG
        + "with patch('app.counts.signature_matches'):\n    signature_matches(b'')\n",
    ),
)


@pytest.mark.parametrize("case", _FLAG_CASES, ids=[case.case_id for case in _FLAG_CASES])
def test_labeled_flag_cases(case: EvaluationCase) -> None:
    findings = NoDiscardedValidationResult().check(Path("app/counts.py"), case.source)
    assert [(finding.message, finding.severity.value) for finding in findings] == [(_FLAG_MESSAGE, "warning")] * int(
        case.expected is ExpectedOutcome.MATCH
    )


def test_raising_flag_validator_stays_an_error() -> None:
    source = _FLAG.replace("    return", "    if not body:\n        raise ValueError('empty body')\n    return")
    [finding] = NoDiscardedValidationResult().check(Path("app/counts.py"), source + "signature_matches(b'')\n")
    assert finding.severity.value == "error"
    assert finding.message != _FLAG_MESSAGE


def test_flag_suppression_tests_and_generated_sources() -> None:
    rule = NoDiscardedValidationResult()
    source = _FLAG_CASES[0].source
    assert len(rule.check(Path("tests/test_counts.py"), source)) == 1
    assert rule.check(Path("generated/counts.py"), source) == []
    assert rule.check(Path("app/counts.py"), source.rstrip() + "  # sarj-noqa: SARJ519 — best-effort probe\n") == []


def test_imported_flag_is_a_warning_that_does_not_block(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.0.0"\n')
    (tmp_path / "signatures.py").write_text(_FLAG)
    target = tmp_path / "webhook.py"
    target.write_text("from signatures import signature_matches\ndef accept(body):\n    signature_matches(body)\n")
    assert main(["check", "--rule", NoDiscardedValidationResult.id, str(target)]) == 0
    assert f"webhook.py:3:5: SARJ519 warning: {_FLAG_MESSAGE}" in capsys.readouterr().out
