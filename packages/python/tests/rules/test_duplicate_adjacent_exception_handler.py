from pathlib import Path
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.duplicate_adjacent_exception_handler import DuplicateAdjacentExceptionHandler


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import RuleExample


_BASE = "try:\n    action()\nexcept ValueError as error:\n    raise RuntimeError('invalid') from error\nexcept TypeError as error:\n    raise RuntimeError('invalid') from error\n"
_CASES = (
    EvaluationCase("identical-adjacent-handlers", Language.PYTHON, _BASE, ExpectedOutcome.MATCH),
    EvaluationCase(
        "initialized-first-party-types",
        Language.PYTHON,
        "class First(Exception): pass\nclass Second(Exception): pass\n"
        + _BASE.replace("ValueError", "First").replace("TypeError", "Second"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("duplicate-type-upstream-owner", Language.PYTHON, _BASE.replace("TypeError", "ValueError")),
    EvaluationCase(
        "overlapping-tuple-upstream-owner",
        Language.PYTHON,
        _BASE.replace("except ValueError", "except (ValueError, TypeError)"),
    ),
    EvaluationCase(
        "no-bound-name",
        Language.PYTHON,
        _BASE.replace(" as error", "").replace(" from error", ""),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "tuple-handler",
        Language.PYTHON,
        _BASE.replace("except ValueError", "except (ValueError, LookupError)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "different-error",
        Language.PYTHON,
        _BASE.replace(
            "except TypeError as error:\n    raise RuntimeError('invalid')",
            "except TypeError as error:\n    raise RuntimeError('unavailable')",
        ),
    ),
    EvaluationCase(
        "different-binding",
        Language.PYTHON,
        _BASE.replace("except TypeError as error:", "except TypeError as other:").replace(
            "RuntimeError('invalid') from error\n", "RuntimeError('invalid') from other\n", 1
        ),
    ),
    EvaluationCase(
        "bare-reraise-upstream", Language.PYTHON, _BASE.replace("raise RuntimeError('invalid') from error", "raise")
    ),
    EvaluationCase(
        "already-combined",
        Language.PYTHON,
        "try:\n    action()\nexcept (ValueError, TypeError) as error:\n    raise RuntimeError('invalid') from error\n",
    ),
    EvaluationCase(
        "unknown-external-error",
        Language.PYTHON,
        "from vendor import ProviderError\n" + _BASE.replace("TypeError", "ProviderError"),
    ),
    EvaluationCase(
        "conditional-error-binding", Language.PYTHON, "if configured:\n    from vendor import ValueError\n" + _BASE
    ),
    EvaluationCase("builtin-shadow", Language.PYTHON, "ValueError = provider_error\n" + _BASE),
    EvaluationCase("builtin-module-alias", Language.PYTHON, "import builtins as native\n" + _BASE),
    EvaluationCase("builtin-import", Language.PYTHON, "from builtins import TypeError\n" + _BASE),
    EvaluationCase("builtin-namespace", Language.PYTHON, "namespace = __builtins__\n" + _BASE),
    EvaluationCase("dynamic-error", Language.PYTHON, _BASE.replace("TypeError as", "errors.TypeError as")),
    EvaluationCase("exception-group", Language.PYTHON, _BASE.replace("except ", "except* ")),
    EvaluationCase(
        "different-comments",
        Language.PYTHON,
        _BASE.replace(
            "except TypeError as error:",
            "except TypeError as error:\n    # Provider failures require a separate rollout decision.",
        ),
    ),
    EvaluationCase("reflection", Language.PYTHON, "ValueError = globals()['failure']\n" + _BASE),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _BASE),
    EvaluationCase(
        "suppressed",
        Language.PYTHON,
        _BASE.replace(
            "except TypeError as error:",
            "except TypeError as error:  # sarj-noqa: SARJ488 -- independent translation seam",
        ),
    ),
    EvaluationCase("malformed", Language.PYTHON, "try:\nexcept (:"),
)


@pytest.mark.parametrize("case", _CASES, ids=tuple(case.case_id for case in _CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = DuplicateAdjacentExceptionHandler().check(Path("app/service.py"), case.source)
    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)
    assert len(findings) <= 1
    assert all(item.severity is Severity.ERROR for item in findings)


@pytest.mark.parametrize(
    "example",
    tuple(DuplicateAdjacentExceptionHandler.public_examples().values()),
    ids=tuple(DuplicateAdjacentExceptionHandler.public_examples()),
)
def test_public_examples(example: RuleExample) -> None:
    assert (
        len(DuplicateAdjacentExceptionHandler().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


def test_three_handlers_emit_one_stable_group() -> None:
    source = _BASE + "except LookupError as error:\n    raise RuntimeError('invalid') from error\n"
    rule = DuplicateAdjacentExceptionHandler()
    findings = rule.check(Path("app/service.py"), source)
    assert findings == rule.check(Path("app/service.py"), source)
    assert [(item.line, item.col) for item in findings] == [(5, 1)]


_DOTTED = """import httpx
async def dispatch(client, call_id):
    try:
        await client.post(call_id)
    except httpx.TimeoutException as timeout:
        message = f"Carrier unreachable for {call_id}"
        raise RuntimeError(message) from timeout
    except httpx.ConnectError as failed:
        message = f"Carrier unreachable for {call_id}"
        raise RuntimeError(message) from failed
"""


def test_imported_types_require_review(subtests: pytest.Subtests) -> None:
    for source in [
        _DOTTED,
        _DOTTED.replace("failed", "timeout"),
        _DOTTED.replace("httpx.ConnectError", "ConnectionError"),
        _DOTTED.replace("httpx.TimeoutException", "(httpx.ConnectTimeout, httpx.ReadTimeout)"),
        _DOTTED.replace("httpx.ConnectError", "(httpx.ConnectError, ConnectionError)"),
        _DOTTED.replace("httpx.", "api.errors.").replace("import httpx", "from vendor import api"),
        _DOTTED.replace("import httpx", "import ftplib")
        .replace("httpx.TimeoutException", "ftplib.all_errors")
        .replace("httpx.ConnectError", "ValueError"),
    ]:
        with subtests.test(source=source):
            path = Path("app/service.py")
            [finding] = DuplicateAdjacentExceptionHandler().check(path, source)
            assert (finding.line, finding.col, finding.severity) == (8, 5, Severity.WARNING)
            assert "eagerly" in finding.message
            assert "flat tuple" in finding.message
            assert not finding.fixes
            assert fix_source(path, source, rule_ids=["duplicate-adjacent-exception-handler"]) == source


@pytest.mark.parametrize("first", ["ValueError", "httpx.TimeoutException"])
def test_deeply_chained_expression_does_not_abort_comparison(first: str) -> None:
    source = (
        "import httpx\n"
        "def translate(action):\n"
        "    try:\n"
        "        action()\n"
        f"    except {first} as left:\n"
        "        return str(left)\n"
        "    except TypeError as right:\n"
        "        return str(right)" + ".strip()" * 140 + "\n"
    )
    assert DuplicateAdjacentExceptionHandler().check(Path("app/service.py"), source) == []


def test_unstable_lookups_or_distinct_translations_are_excluded(subtests: pytest.Subtests) -> None:
    for source in [
        _DOTTED.replace("import httpx", "if enabled: import httpx"),
        _DOTTED.replace("import httpx", "") + "import httpx\n",
        _DOTTED.replace("client, call_id", "client, call_id, httpx"),
        _DOTTED + "httpx.ConnectError = substitute\n",
        _DOTTED + "setattr(httpx, 'ConnectError', substitute)\n",
        _DOTTED.replace("httpx.ConnectError", "httpx.TimeoutException"),
        _DOTTED.replace("httpx.ConnectError", "lookup().ConnectError"),
        _DOTTED.replace("httpx.ConnectError", "(httpx.ConnectError, *others)"),
        _DOTTED.replace("httpx.ConnectError", "(httpx.ConnectError, httpx.TimeoutException)"),
        _DOTTED.replace("httpx.ConnectError", "(httpx.ConnectError, unknown.Error)"),
        _DOTTED.replace("httpx.ConnectError", "(httpx.ConnectError, (ValueError,))"),
        _DOTTED.replace("client, call_id", "client, call_id, failed"),
        _DOTTED.replace("    try:", "    global timeout\n    try:"),
        _DOTTED + "    return failed\n",
        _DOTTED.replace("from failed", "from timeout"),
        _DOTTED.replace("from failed", "from transform(failed)"),
        _DOTTED.replace("from timeout", "from (lambda: timeout)()").replace("from failed", "from (lambda: failed)()"),
        _DOTTED.replace("from failed", "from failed  # separate contract"),
        _DOTTED.replace("    try:", "    observe(locals())\n    try:"),
    ]:
        with subtests.test(source=source):
            assert DuplicateAdjacentExceptionHandler().check(Path("app/service.py"), source) == []


def test_warning_does_not_hide_an_existing_error_or_change_its_fix() -> None:
    source = "import api\n" + _BASE.replace(
        "except ValueError",
        "except api.Invalid as error:\n    raise RuntimeError('invalid') from error\nexcept ValueError",
    )
    path = Path("app/service.py")
    findings = DuplicateAdjacentExceptionHandler().check(path, source)
    assert [(item.line, item.severity) for item in findings] == [(6, Severity.WARNING), (8, Severity.ERROR)]
    fixed = fix_source(path, source, rule_ids=["duplicate-adjacent-exception-handler"])
    assert "except api.Invalid as error:" in fixed
    assert "except (ValueError, TypeError) as error:" in fixed


@pytest.mark.parametrize("mutation", ["", "First = external\n", "if enabled:\n    class First(Exception): pass\n"])
def test_resolved_first_party_exceptions(tmp_path: Path, mutation: str) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").touch()
    errors = package / "errors.py"
    path = package / "service.py"
    errors.write_text(
        f"class Failure(Exception): pass\nclass First(Failure): pass\nclass Second(Failure): pass\n{mutation}"
    )
    source = (
        f"from app.errors import First, Second\n{_BASE.replace('ValueError', 'First').replace('TypeError', 'Second')}"
    )
    path.write_text(source)
    sources = {errors: errors.read_text(), path: source}
    rule = DuplicateAdjacentExceptionHandler()
    rule.prepare(ProjectIndexSet.build(list(sources), sources))
    assert bool(rule.check(path, source)) is (not mutation)


@pytest.mark.parametrize("initialize_before_call", [False, True])
def test_later_class_initialization_is_not_proven_by_a_function_definition(
    tmp_path: Path, *, initialize_before_call: bool
) -> None:
    source = (
        "class First(Exception): pass\n"
        "def translate():\n"
        "    try:\n        raise First('invalid')\n"
        "    except First as error:\n        return 'handled'\n"
        "    except Second as error:\n        return 'handled'\n"
    )
    declaration = "class Second(Exception): pass\n"
    call = "assert translate() == 'handled'\n"
    source += declaration + call if initialize_before_call else call + declaration
    assert DuplicateAdjacentExceptionHandler().check(Path("app/service.py"), source) == []
    combined = source.replace("except First as error", "except (First, Second) as error").replace(
        "    except Second as error:\n        return 'handled'\n", ""
    )
    for index, program in enumerate((source, combined)):
        path = tmp_path / f"translation_{index}.py"
        path.write_text(program)
        result = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=10, check=False)
        if index == 1 and not initialize_before_call:
            assert result.returncode == 1
            assert "NameError" in result.stderr
        else:
            assert result.returncode == 0, result.stderr


def test_mutated_builtin_namespace_invalidates_native_exception_types(tmp_path: Path) -> None:
    source = (
        "import builtins\nsaved = builtins.TypeError\nclass NotAnException: pass\n"
        "def translate():\n    try:\n        raise ValueError('input')\n"
        "    except ValueError:\n        return 'handled'\n"
        "    except TypeError:\n        return 'handled'\n"
        "try:\n    builtins.TypeError = NotAnException\n    assert translate() == 'handled'\n"
        "finally:\n    builtins.TypeError = saved\n"
    )
    assert DuplicateAdjacentExceptionHandler().check(Path("app/service.py"), source) == []
    combined = source.replace("except ValueError:", "except (ValueError, TypeError):").replace(
        "    except TypeError:\n        return 'handled'\n", ""
    )
    for index, program in enumerate((source, combined)):
        path = tmp_path / f"translation_{index}.py"
        path.write_text(program)
        result = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=10, check=False)
        if index == 0:
            assert result.returncode == 0, result.stderr
        else:
            assert result.returncode == 1
            assert "catching classes that do not inherit from BaseException" in result.stderr
