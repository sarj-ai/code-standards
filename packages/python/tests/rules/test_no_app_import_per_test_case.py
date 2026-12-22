from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_app_import_per_test_case import NoAppImportPerTestCase


_HEADER = "import asyncio\nimport subprocess\nimport sys\nfrom textwrap import dedent\n\nimport pytest\n\n"
_CASES = "@pytest.mark.parametrize('case', ['a', 'b'])\n"


def _findings(tmp_path: Path, body: str) -> int:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "shop"\n', encoding="utf-8")
    (tmp_path / "shop").mkdir()
    for module in ("__init__", "main"):
        (tmp_path / "shop" / f"{module}.py").write_text("NAME = 'shop'\n", encoding="utf-8")
    test_file = tmp_path / "tests" / "test_start.py"
    test_file.parent.mkdir()
    source = _HEADER + body
    test_file.write_text(source, encoding="utf-8")
    return len(NoAppImportPerTestCase().check(test_file, source))


def _test(arguments: str, *, decorator: str = _CASES, launcher: str = "subprocess.run") -> str:
    return f"{decorator}def test_starts(case):\n    assert {launcher}([sys.executable, {arguments}]).returncode == 0\n"


def test_documented_examples() -> None:
    verify_native_rule(NoAppImportPerTestCase, analyze)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(_test('"-c", "import shop.main"'), id="inline-import"),
        pytest.param(_test('"-c", "from shop.main import NAME"'), id="inline-from-import"),
        pytest.param(_test('"-m", "shop.main"'), id="module"),
        pytest.param(_test('"-I", "-c", "import shop.main"'), id="after-interpreter-options"),
        pytest.param(_test('"-c", dedent("""\\n        import shop.main\\n    """)'), id="dedented"),
        pytest.param('PROGRAM = "import shop.main"\n\n' + _test('"-c", PROGRAM'), id="module-constant"),
        pytest.param(_test('"-c", "import shop.main"', launcher="subprocess.Popen"), id="popen"),
        pytest.param(
            _test('"-c", "import shop.main"', decorator="@pytest.mark.parametrize('case', CASES)\n"),
            id="cases-from-a-name",
        ),
        pytest.param(
            f"{_CASES}async def test_starts(case):\n"
            '    assert await asyncio.create_subprocess_exec(sys.executable, "-c", "import shop.main")\n',
            id="asyncio",
        ),
    ],
)
def test_reports_an_application_import_repeated_for_every_case(tmp_path: Path, body: str) -> None:
    assert _findings(tmp_path, body) == 1


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(_test('"-c", "import shop.main"', decorator=""), id="one-case"),
        pytest.param(
            _test('"-c", "import shop.main"', decorator="@pytest.mark.parametrize('case', ['a'])\n"),
            id="single-parameter",
        ),
        pytest.param(_test('"-c", "import json"'), id="standard-library"),
        pytest.param(_test('"scripts/guard_plan.py", case'), id="standalone-script"),
        pytest.param(_test('"-c", case'), id="program-from-a-parameter"),
        pytest.param(
            _test('"-c", "import importlib, sys; importlib.import_module(sys.argv[1])", case'), id="module-argument"
        ),
        pytest.param(_test('"-c", "import shop.("'), id="malformed-program"),
        pytest.param(
            f'{_CASES}def test_starts(case):\n    assert subprocess.run(["shop", case])\n', id="other-program"
        ),
        pytest.param(
            f"{_CASES}def test_starts(case):\n"
            '    subprocess.run([sys.executable, "-c", "import shop.main"])'
            "  # sarj-noqa: SARJ803 -- each case sets import-time environment\n"
            "    assert case\n",
            id="suppressed",
        ),
    ],
)
def test_ignores_cheap_single_or_unknown_launches(tmp_path: Path, body: str) -> None:
    assert _findings(tmp_path, body) == 0


@pytest.mark.parametrize(
    ("package", "arguments", "findings"),
    [
        pytest.param("acme/platform/agent", '"-c", "from acme.platform.agent import NAME"', 1, id="namespace"),
        pytest.param("src/acme/agent", '"-c", "from acme.agent import NAME"', 1, id="namespace-in-src"),
        pytest.param("src", '"-m", "src.main"', 1, id="package-named-src"),
        pytest.param("acme/platform/logging", '"-c", "import logging"', 0, id="standard-library-name"),
        pytest.param("acme/platform/json", '"-m", "json.tool"', 0, id="standard-library-module"),
        pytest.param("acme/platform/yaml", '"-c", "import yaml"', 0, id="third-party-name"),
    ],
)
def test_matches_a_package_by_its_import_path(tmp_path: Path, package: str, arguments: str, findings: int) -> None:
    distribution = tmp_path / "service"
    location = distribution / package
    location.mkdir(parents=True)
    (distribution / "pyproject.toml").write_text('[project]\nname = "service"\n', encoding="utf-8")
    (location / "__init__.py").write_text("NAME = 'service'\n", encoding="utf-8")

    assert _findings(tmp_path, _test(arguments)) == findings
