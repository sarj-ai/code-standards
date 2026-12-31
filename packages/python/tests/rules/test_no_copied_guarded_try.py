from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic
from sarj_python_lint.rules.no_copied_guarded_try import NoCopiedGuardedTry


_IMPORTS = "from app.log import logger\nfrom app.settings import is_enabled\n\n\n"
_RUNNER = """\
from app.log import logger
from app.settings import is_enabled


async def run_for_usage(event, work):
    if not is_enabled():
        return None
    try:
        return await work()
    except TimeoutError:
        logger.warning("slow", usage_event=event)
        return None
    except Exception:
        logger.exception("failed", usage_event=event)
        return None
"""
_COPY = """\
async def {name}(loan):
    if not is_enabled():
        return
    try:
        await send(loan)
    except Exception:
        logger.exception("failed")
"""


def _copy(name: str = "report") -> str:
    return _COPY.format(name=name)


def _findings(root: Path, modules: dict[str, str]) -> list[Diagnostic]:
    files = {"pyproject.toml": '[project]\nname = "example"\nversion = "1"\n', "app/__init__.py": "", **modules}
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return analyze([NoCopiedGuardedTry.id], [root / name for name in files])


def test_documented_examples() -> None:
    verify_native_rule(NoCopiedGuardedTry, analyze)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_IMPORTS + _copy(), id="same-import"),
        pytest.param(
            (_IMPORTS + _copy())
            .replace("import is_enabled", "import is_enabled as usage_on")
            .replace("not is_enabled", "not usage_on"),
            id="renamed-import",
        ),
        pytest.param(
            (_IMPORTS + _copy())
            .replace("from app.settings import is_enabled", "from app import settings")
            .replace("not is_enabled", "not settings.is_enabled"),
            id="module-import",
        ),
        pytest.param(_IMPORTS + "class Loans:\n    " + _copy().replace("\n", "\n    "), id="method"),
        pytest.param(
            _IMPORTS + _copy().replace("(loan):\n", '(loan):\n    """Report a loan."""\n'), id="after-a-docstring"
        ),
        pytest.param(_IMPORTS + _copy().replace("        return\n", "        return {}\n"), id="other-default"),
    ],
)
def test_names_the_shared_function(tmp_path: Path, source: str) -> None:
    [finding] = _findings(tmp_path, {"app/usage.py": _RUNNER, "app/loans.py": source})

    assert finding.path.name == "loans.py"
    assert "`run_for_usage` in `app.usage`" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_IMPORTS + _copy().replace("is_enabled()", "is_enabled(loan)"), id="check-takes-a-value"),
        pytest.param(_IMPORTS + _copy().replace("not is_enabled", "not loan.is_enabled"), id="check-on-a-parameter"),
        pytest.param(_IMPORTS + _copy().replace("(loan):", "(loan, is_enabled):"), id="check-is-a-parameter"),
        pytest.param(_IMPORTS.replace("app.settings", "app.audit") + _copy(), id="another-function-with-the-same-name"),
        pytest.param(_IMPORTS + _copy().replace("except Exception", "except ValueError"), id="one-error"),
        pytest.param(_IMPORTS + _copy() + "        raise\n", id="raises-again"),
        pytest.param(_IMPORTS + _copy() + "    finally:\n        loan.close()\n", id="cleans-up"),
        pytest.param(_IMPORTS + _copy() + "    loan.reported = True\n", id="does-more-after"),
        pytest.param(_IMPORTS + _copy().replace("    try:", "    loan.seen()\n    try:"), id="does-more-before"),
        pytest.param(_IMPORTS + _copy().replace("await send(loan)", "yield loan"), id="generator"),
        pytest.param(
            _IMPORTS + _copy().replace("async def", "def").replace("await send", "send"), id="cannot-await-the-work"
        ),
        pytest.param(_IMPORTS + _copy().replace("(loan)", "(send, loan)", 1), id="takes-the-work-too"),
    ],
)
def test_accepts_other_functions(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path, {"app/usage.py": _RUNNER, "app/loans.py": source}) == []


@pytest.mark.parametrize(
    "work",
    [
        pytest.param("await send(loan, at=clock())", id="value-in-the-call"),
        pytest.param("at = clock()\n        await send(loan, at)", id="value-in-a-name"),
        pytest.param("if clock() > loan.due:\n            await send(loan)", id="value-in-a-condition"),
    ],
)
def test_a_function_given_only_a_value_reader_is_a_copy(tmp_path: Path, work: str) -> None:
    source = _IMPORTS + _copy().replace("(loan):", "(loan, clock):").replace("await send(loan)", work)
    assert _findings(tmp_path, {"app/loans.py": source, "app/returns.py": _IMPORTS + _copy("returns")}) == []

    [finding] = _findings(tmp_path, {"app/usage.py": _RUNNER, "app/loans.py": source, "app/returns.py": ""})

    assert finding.path.name == "loans.py"
    assert "`run_for_usage` in `app.usage`" in finding.message


@pytest.mark.parametrize(
    "work",
    [
        pytest.param("await work()", id="awaited"),
        pytest.param("async with timeout(2):\n            return await work()", id="returned-in-a-block"),
        pytest.param("return await asyncio.wait_for(work(), timeout=2)", id="returned-with-a-time-limit"),
        pytest.param("await wait_for(work(), 2)", id="awaited-with-a-time-limit"),
        pytest.param("result = await work()\n        return result", id="returned-by-name"),
        pytest.param("result: str = await work()\n        return result", id="returned-by-annotated-name"),
    ],
)
def test_names_a_shared_function_however_it_runs_the_work(tmp_path: Path, work: str) -> None:
    runner = _RUNNER.replace("return await work()", work)

    [finding] = _findings(tmp_path, {"app/usage.py": runner, "app/loans.py": _IMPORTS + _copy()})

    assert finding.path.name == "loans.py"
    assert "`run_for_usage` in `app.usage`" in finding.message


def test_reports_the_third_copy_without_a_shared_function(tmp_path: Path) -> None:
    modules = {f"app/{name}.py": _IMPORTS + _copy(name) for name in ("loans", "returns")}
    assert _findings(tmp_path, modules) == []

    modules["app/renewals.py"] = _IMPORTS + _copy("renewals")
    findings = _findings(tmp_path, modules)

    assert sorted(item.path.name for item in findings) == ["loans.py", "renewals.py", "returns.py"]
    assert all("checks `is_enabled`" in item.message for item in findings)


def test_a_private_runner_is_not_offered(tmp_path: Path) -> None:
    modules = {
        "app/usage.py": _RUNNER.replace("run_for_usage", "_run_for_usage"),
        "app/loans.py": _IMPORTS + _copy(),
    }

    assert _findings(tmp_path, modules) == []


@pytest.mark.parametrize("path", ["tests/test_loans.py", "app/migrations/loans.py", "scripts/loans.py"])
def test_ignores_code_that_does_not_ship(tmp_path: Path, path: str) -> None:
    assert _findings(tmp_path, {"app/usage.py": _RUNNER, path: _IMPORTS + _copy()}) == []


def test_can_be_suppressed(tmp_path: Path) -> None:
    source = _IMPORTS + _copy().replace("(loan):", "(loan):  # sarj-noqa: SARJ841 -- the send must not be cut short")

    assert _findings(tmp_path, {"app/usage.py": _RUNNER, "app/loans.py": source}) == []
