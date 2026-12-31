from __future__ import annotations

from pathlib import Path
import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_unused_private_default import NoUnusedPrivateDefault


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint.rule_base import Diagnostic


_RULE = NoUnusedPrivateDefault.id
_GREET = "def greet(name, tone='kind'):\n    return name, tone\n"
_OWN = _GREET + "\n\ngreet('Sara', 'dry')\n"
_IMPORT = "from app.greeting import greet\n\n"
_CALL = _IMPORT + "greet('Omar', 'dry')\n"
_APPLICATION = "[project]\nname = 'fixture'\nversion = '0.1.0'\n"
_BUILD = "\n[build-system]\nrequires = ['hatchling']\nbuild-backend = 'hatchling.build'\n"


def _check(root: Path, files: Mapping[str, str], *, path: str = "app/greeting.py") -> list[Diagnostic]:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name, source in {"pyproject.toml": _APPLICATION, path: _GREET, **files}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(source, encoding="utf-8")
    return analyze([_RULE], [root / path])


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({"app/greeting.py": _OWN}, id="own-module"),
        pytest.param({"app/greeting.py": _OWN.replace("greet", "_greet")}, id="private-is-reported-once"),
        pytest.param({"app/run.py": _CALL}, id="import"),
        pytest.param(
            {"app/greeting.py": _OWN + "getattr(chunk, 'usage')\nmodel.eval()\n"}, id="own-lookup-on-an-object"
        ),
        pytest.param({"app/run.py": _CALL.replace("'dry'", "tone='dry'")}, id="keyword"),
        pytest.param(
            {"app/run.py": _CALL.replace("greet\n", "greet as hello\n").replace("\ngreet(", "\nhello(")}, id="alias"
        ),
        pytest.param({"app/run.py": _CALL.replace("app.greeting", ".greeting")}, id="relative-import"),
        pytest.param({"app/api/run.py": _CALL.replace("app.greeting", "..greeting")}, id="relative-import-from-parent"),
        pytest.param({"app/run.py": "from . import greeting\n\ngreeting.greet('Omar', 'dry')\n"}, id="relative-module"),
        pytest.param({"app/run.py": "from app import greeting\n\ngreeting.greet('Omar', 'dry')\n"}, id="module-member"),
        pytest.param({"app/run.py": "import app.greeting\n\napp.greeting.greet('Omar', 'dry')\n"}, id="dotted-module"),
        pytest.param({"app/run.py": "import app.greeting as g\n\ng.greet('Omar', 'dry')\n"}, id="module-alias"),
        pytest.param({"scripts/run.py": _CALL.replace("app.greeting", "greeting")}, id="script-path"),
        pytest.param({"app/run.py": "def run():\n    " + _CALL.replace("\n\n", "\n    ")}, id="import-in-a-function"),
        pytest.param(
            {
                "app/greeting.py": "async " + _GREET,
                "app/run.py": _IMPORT + "async def run():\n    await greet('Omar', 'dry')\n",
            },
            id="async",
        ),
        pytest.param({"app/run.py": _CALL, "tests/test_run.py": _CALL}, id="test-passes-it-too"),
        pytest.param({"app/run.py": _CALL, "app/other.py": "# greet lives in app.greeting\n"}, id="comment"),
        pytest.param({"app/run.py": _CALL, "app/other.py": "greeter('Omar')\n"}, id="longer-name"),
        pytest.param({"app/run.py": _CALL, "app/other.py": "import json\n\njson.greet('Omar')\n"}, id="other-module"),
        pytest.param(
            {"app/run.py": _CALL, "app/other.py": "from json import greet\n\ngreet('Omar')\n"}, id="other-import"
        ),
        pytest.param(
            {"app/run.py": _CALL, "app/other.py": "def greet(name): ...\n\n\ngreet('Omar')\n"}, id="other-function"
        ),
        pytest.param({"app/run.py": _CALL, "docs/usage.md": "Each greeter says hello.\n"}, id="longer-word-in-prose"),
        pytest.param({"app/run.py": _CALL, "baseline.json": '["app/greeting.py greet"]\n'}, id="diagnostic-baseline"),
        pytest.param(
            {"app/run.py": _CALL, "tests/greeting_baseline.txt": "app/greeting.py::greet\n"}, id="text-baseline"
        ),
        pytest.param({"app/run.py": _CALL, "Makefile": "hello:\n\t# see greet\n\techo\n"}, id="comment-in-a-makefile"),
        pytest.param({"app/run.py": _CALL, "app/other.ts": "greet('Omar')\n"}, id="typescript"),
        pytest.param({"app/run.py": _CALL, "pyproject.toml": _APPLICATION + _BUILD}, id="package-of-an-application"),
        pytest.param({"app/run.py": _CALL, "setup.py": "def set_up(): ...\n"}, id="module-named-setup"),
        pytest.param(
            {"app/run.py": _CALL, "app/pyproject.toml": "[tool.ruff]\nline-length = 100\n"}, id="settings-only-manifest"
        ),
        pytest.param(
            {
                "app/greeting.py": _GREET.replace("name, tone='", "name, mood='calm', *, tone='"),
                "app/run.py": _IMPORT + "greet('Omar', tone='dry')\n",
            },
            id="keyword-only-after-a-default-in-use",
        ),
    ],
)
def test_reports_a_default_that_every_call_in_the_repository_passes(tmp_path: Path, files: dict[str, str]) -> None:
    assert len(_check(tmp_path, files)) == 1


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({}, id="never-called"),
        pytest.param(
            {"app/greeting.py": _GREET + _GREET, "app/run.py": _CALL}, id="defined-twice-and-called-elsewhere"
        ),
        pytest.param({"app/run.py": _CALL, ".gitignore": "app/greeting.py\n"}, id="ignored-file"),
        pytest.param(
            {
                "app/run.py": _CALL,
                "pyproject.toml": _APPLICATION + "license = 'MIT'\n" + _BUILD,
                "app/pyproject.toml": "[tool.ruff]\nline-length = 100\n",
            },
            id="published-around-a-settings-only-manifest",
        ),
        pytest.param(
            {
                "app/run.py": _CALL,
                "app/other.py": "try:\n    from app import greeting\nexcept ImportError:\n    import json as greeting\n\ngreeting.greet('Omar', 'dry')\n",
            },
            id="fallback-module",
        ),
        pytest.param({"app/run.py": _IMPORT + "greet('Omar')\n"}, id="no-call-passes-it"),
        pytest.param({"app/run.py": _CALL + "greet('Sara')\n"}, id="one-call-omits-it"),
        pytest.param({"app/greeting.py": _OWN + "greet('Omar')\n"}, id="own-call-omits-it"),
        pytest.param({"app/run.py": _CALL, "tests/test_run.py": _IMPORT + "greet('Omar')\n"}, id="test-omits-it"),
        pytest.param({"tests/test_run.py": _CALL}, id="called-in-tests-only"),
        pytest.param({"testing/run.py": _CALL}, id="called-in-test-support-only"),
        pytest.param({"app/run.py": _CALL + "greet(*names)\n"}, id="unpacked-arguments"),
        pytest.param({"app/run.py": _CALL + "greet('Omar', **options)\n"}, id="unpacked-keywords"),
        pytest.param({"app/run.py": _CALL + "greet('Omar', 'dry', 1)\n"}, id="too-many-arguments"),
        pytest.param({"app/run.py": _CALL + "map(greet, names)\n"}, id="passed-as-a-value"),
        pytest.param({"app/greeting.py": _OWN + "map(greet, names)\n"}, id="own-value"),
        pytest.param({"app/run.py": _CALL + "partial(greet, 'Omar', 'dry')\n"}, id="partial"),
        pytest.param({"app/run.py": _CALL + "@greet\ndef run(): ...\n"}, id="used-as-a-decorator"),
        pytest.param(
            {"app/run.py": "from app import greeting\n\ngreeting.greet('Omar', 'dry')\nmap(greeting.greet, names)\n"},
            id="member-value",
        ),
        pytest.param({"app/run.py": _CALL + "patch('app.greeting.greet')\n"}, id="string"),
        pytest.param({"app/run.py": _CALL, "app/other.py": "run('\\ngreet(1)')\n"}, id="string-after-an-escape"),
        pytest.param({"app/greeting.py": _OWN + "HOOK = 'greet'\n"}, id="own-string"),
        pytest.param({"app/greeting.py": "__all__ = ['greet']\n" + _OWN}, id="own-exports"),
        pytest.param({"app/greeting.py": _OWN + "globals()[name]()\n"}, id="own-dynamic-lookup"),
        pytest.param({"app/greeting.py": "from app.words import *\n" + _OWN}, id="own-star-import"),
        pytest.param({"app/greeting.py": _OWN + _GREET}, id="defined-twice"),
        pytest.param(
            {"app/greeting.py": _GREET + "\n\ndef run(greet):\n    greet('Omar', 'dry')\n", "app/run.py": _CALL},
            id="own-parameter-with-its-name",
        ),
        pytest.param({"app/run.py": _CALL, "app/__init__.py": "from app.greeting import greet\n"}, id="package-export"),
        pytest.param(
            {
                "app/run.py": _CALL,
                "app/api.py": _IMPORT,
                "app/other.py": "from app.api import greet\n\ngreet('Omar')\n",
            },
            id="imported-from-an-importer",
        ),
        pytest.param(
            {"app/run.py": _CALL, "app/api.py": _IMPORT, "app/other.py": "from app import api\n\napi.greet('Omar')\n"},
            id="member-of-an-importer",
        ),
        pytest.param(
            {
                "app/run.py": _CALL,
                "app/__init__.py": "from .greeting import *\n",
                "x.py": "from app import greet\n\ngreet(1)\n",
            },
            id="package-with-a-star-import",
        ),
        pytest.param(
            {"app/run.py": _CALL, "app/other.py": "from app.greeting import *\n\ngreet('Omar')\n"}, id="star-import"
        ),
        pytest.param(
            {"app/run.py": _CALL, "x.py": "from renamed.greeting import greet\n\ngreet(1)\n"}, id="unknown-root"
        ),
        pytest.param(
            {"x/greeting.py": _GREET, "x/run.py": "from greeting import greet\n\ngreet('Omar', 'dry')\n"},
            id="two-modules-fit-the-import",
        ),
        pytest.param({"app/run.py": _CALL + "service.greet('Omar', 'dry')\n"}, id="member-of-an-object"),
        pytest.param(
            {"app/run.py": _CALL, "app/other.py": _CALL + "def run(greet):\n    greet('Omar', 'dry')\n"},
            id="parameter-hides-the-import",
        ),
        pytest.param(
            {"app/run.py": "from app import greeting\n\n\ndef run(greeting):\n    greeting.greet('Omar', 'dry')\n"},
            id="parameter-hides-the-module",
        ),
        pytest.param(
            {
                "app/run.py": _CALL,
                "app/other.py": "try:\n    from app.greeting import greet\nexcept ImportError:\n    from json import greet\n\ngreet('Omar', 'dry')\n",
            },
            id="fallback-import",
        ),
        pytest.param({"app/run.py": _CALL, "app/other.py": "def broken(:\n    greet\n"}, id="syntax-error"),
        pytest.param({"app/run.py": _CALL, "docs/usage.md": "Run `greet(name)`.\n"}, id="documentation"),
        pytest.param({"app/run.py": _CALL, "run.sh": "# hello\npython -c 'greet(1)'\n"}, id="shell-script"),
        pytest.param(
            {"app/run.py": _CALL, "pyproject.toml": _APPLICATION + "scripts.hello = 'app.greeting:greet'\n"},
            id="entry-point",
        ),
        pytest.param({"app/run.py": _CALL, "app/greeting.pyi": "def greet(name, tone=...): ...\n"}, id="stub"),
        pytest.param(
            {"app/run.py": _CALL, "vendor/run.py": _IMPORT + "greet('Omar')\n"}, id="folder-outside-the-index"
        ),
        pytest.param({"app/run.py": _CALL, ".gitmodules": ""}, id="submodules"),
        pytest.param({"app/greeting.py": "@cache\n" + _OWN}, id="decorated"),
        pytest.param({"app/greeting.py": _OWN.replace("greet(name", "greet[T](name")}, id="generic"),
        pytest.param({"app/greeting.py": _OWN.replace("'kind'", "'kind', *rest")}, id="rest-arguments"),
        pytest.param({"app/greeting.py": _OWN.replace("'kind'", "'kind', **rest")}, id="rest-keywords"),
        pytest.param(
            {"app/greeting.py": "if flag:\n    " + _GREET.replace("\n    ", "\n        "), "app/run.py": _CALL},
            id="conditional-definition",
        ),
        pytest.param({"app/greeting.py": _OWN.replace("greet", "main")}, id="main"),
        pytest.param({"app/greeting.py": "# Code generated by a tool. DO NOT EDIT.\n" + _OWN}, id="generated"),
        pytest.param(
            {
                "app/greeting.py": _OWN.replace("name, tone='", "name='Sara', tone='").replace(
                    "'Sara', 'dry')", "tone='dry')"
                )
            },
            id="follows-a-default-in-use",
        ),
        pytest.param(
            {"app/greeting.py": _GREET.replace("tone='kind'", "*, mood=KIND, tone=KIND") + "\n\ngreet(1, tone=2)\n"},
            id="shared-constant",
        ),
        *(
            pytest.param(
                {"app/run.py": _CALL, "pyproject.toml": _APPLICATION + field + _BUILD}, id=f"published-{field[:4]}"
            )
            for field in (
                "readme = 'README.md'\n",
                "license = 'MIT'\n",
                "keywords = ['greeting']\n",
                "classifiers = ['Topic :: Utilities']\n",
                "urls.Source = 'https://example.com'\n",
            )
        ),
        pytest.param({"app/run.py": _CALL, "pyproject.toml": _BUILD}, id="published-with-its-metadata-elsewhere"),
        pytest.param({"app/run.py": _CALL, "pyproject.toml": "[project\n"}, id="broken-manifest"),
        pytest.param(
            {"app/run.py": _CALL, "setup.py": "from setuptools import setup\n\nsetup()\n"}, id="setuptools-script"
        ),
    ],
)
def test_keeps_a_public_default_that_a_caller_may_use(tmp_path: Path, files: dict[str, str]) -> None:
    assert _check(tmp_path, files) == []


@pytest.mark.parametrize("path", ["tests/greeting.py", "testing/greeting.py", "app/greeting.pyi"])
def test_skips_tests_and_stubs(tmp_path: Path, path: str) -> None:
    assert _check(tmp_path, {path: _OWN}, path=path) == []


def test_reports_a_function_of_a_package_module(tmp_path: Path) -> None:
    files = {"app/run.py": "from app import greet\n\ngreet('Omar', 'dry')\n"}
    assert len(_check(tmp_path, files, path="app/__init__.py")) == 1


def test_silent_without_the_project(tmp_path: Path) -> None:
    assert len(_check(tmp_path, {"app/greeting.py": _OWN})) == 1
    assert NoUnusedPrivateDefault().check(tmp_path / "app" / "greeting.py", _OWN) == []


def test_silent_outside_a_repository(tmp_path: Path) -> None:
    path = tmp_path / "greeting.py"
    path.write_text(_OWN, encoding="utf-8")
    assert analyze([_RULE], [path]) == []


def test_describes_the_finding(tmp_path: Path) -> None:
    assert len(_check(tmp_path, {"app/run.py": _CALL})) == 1
    [finding] = analyze([_RULE], [tmp_path / "app" / "greeting.py"])
    assert (finding.line, finding.col, finding.severity) == (1, 17, Severity.WARNING)
    assert finding.message == (
        "Every call of `greet` passes `tone`; delete the default, so that the type checker reports a call that forgets it"
    )
    assert [fix.safety for fix in finding.fixes] == [AutofixPolicy.SUGGESTION]


@pytest.mark.parametrize(
    ("files", "count"),
    [
        pytest.param({}, 10, id="every-call-passes-it"),
        pytest.param(
            {"app/other.py": "from app.greeting9 import greet9\n\ngreet9('Sara')\n"}, 9, id="last-one-omits-it"
        ),
        pytest.param({"app/other.py": "run('\\ngreet9(1)')\n"}, 9, id="string-after-an-escape"),
        pytest.param({"docs/usage.md": "greet9(name)\n"}, 9, id="documentation"),
    ],
)
def test_a_run_over_many_files_finds_the_same_callers(tmp_path: Path, files: dict[str, str], count: int) -> None:
    modules = {f"app/greeting{number}.py": _GREET.replace("greet", f"greet{number}") for number in range(10)}
    calls = "".join(
        f"from app.greeting{number} import greet{number}\n\ngreet{number}('Omar', 'dry')\n" for number in range(10)
    )
    _check(tmp_path, {**modules, "app/run.py": calls, **files})
    assert len(analyze([_RULE], [tmp_path / name for name in modules])) == count
