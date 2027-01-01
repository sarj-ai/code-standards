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
        pytest.param({"app/greeting.py": _OWN.replace("greet", "_greet")}, id="private-is-reported-once"),
        pytest.param({"app/run.py": _CALL}, id="import"),
        pytest.param(
            {
                "app/greeting.py": _OWN + "getattr(chunk, 'usage')\nmodel.eval()\n",
                "app/run.py": _CALL,
            },
            id="own-lookup-on-an-object",
        ),
        pytest.param({"app/run.py": _CALL.replace("'dry'", "tone='dry'")}, id="keyword"),
        pytest.param({"app/run.py": _CALL + "#" + "x" * 32_768 + "\n"}, id="large-caller"),
        pytest.param(
            {
                "app/run.py": _CALL,
                "app/broken.py": "def broken(greeting:\n",
                **{f"app/words{number}.py": f"greeting = {number}\n" for number in range(30)},
                **{f"app/other{number}.py": "from app.greeting import Words\n" for number in range(30)},
            },
            id="module-with-a-common-name",
        ),
        pytest.param(
            {
                "app/run.py": _CALL,
                "tests/test_run.py": "from app import greeting, run\n\nsetattr(greeting, 'words', [])\nassert greeting.words == run.words\n",
            },
            id="test-reads-other-members-of-the-module",
        ),
        pytest.param(
            {
                "app/run.py": _CALL,
                "tests/test_units.py": "def stem(unit):\n    return unit.removesuffix('.greeting')\n",
            },
            id="file-extension",
        ),
        pytest.param({"app/run.py": _CALL.replace("app.greeting", ".greeting")}, id="relative-import"),
        pytest.param({"app/api/run.py": _CALL.replace("app.greeting", "..greeting")}, id="relative-import-from-parent"),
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
        pytest.param({"app/greeting.py": _OWN}, id="own-module-only"),
        pytest.param({"app/run.py": "def run():\n    " + _CALL.replace("\n\n", "\n    ")}, id="import-in-a-function"),
        pytest.param(
            {"app/run.py": _CALL, "tests/greeting_baseline.txt": "app/greeting.py::greet\n"}, id="text-baseline"
        ),
        pytest.param({"app/run.py": _CALL, "Makefile": "hello:\n\t# see greet\n\techo\n"}, id="comment-in-a-makefile"),
        pytest.param(
            {
                "app/run.py": _CALL,
                "app/compat.py": "import app\n\nexported = app.greeting\n",
                "app/uses_compat.py": "from app.compat import exported\n\ngetattr(exported, command)('Omar')\n",
            },
            id="qualified-module-escape",
        ),
        pytest.param(
            {"app/run.py": _CALL, "app/greeting/__init__.py": "# Package shadows the module.\n"},
            id="package-shadows-module",
        ),
        pytest.param(
            {"app/run.py": _CALL + "#" + "x" * 524_288 + "\n"},
            id="caller-exceeds-analysis-budget",
        ),
        pytest.param(
            {"app/run.py": _CALL.replace("greet\n", "greet as hello\n").replace("\ngreet(", "\nhello(")}, id="alias"
        ),
        pytest.param({"app/run.py": "from . import greeting\n\ngreeting.greet('Omar', 'dry')\n"}, id="relative-module"),
        pytest.param({"app/run.py": "from app import greeting\n\ngreeting.greet('Omar', 'dry')\n"}, id="module-member"),
        pytest.param({"app/run.py": "import app.greeting\n\napp.greeting.greet('Omar', 'dry')\n"}, id="dotted-module"),
        pytest.param({"app/run.py": "import app.greeting as g\n\ng.greet('Omar', 'dry')\n"}, id="module-alias"),
        pytest.param({"scripts/run.py": _CALL.replace("app.greeting", "greeting")}, id="script-path"),
        pytest.param(
            {"app/run.py": "from greeting import greet\n\ngreet('Omar', 'dry')\n"}, id="import-from-the-same-folder"
        ),
        pytest.param(
            {"app/run.py": _CALL, "load.py": "import app as a\n\na.greeting.greet('Omar', 'dry')\n"},
            id="member-of-a-renamed-package",
        ),
        pytest.param(
            {"app/run.py": _CALL, "app/main.py": "from app import run\n\nrun.start()\n"}, id="importer-held-as-a-module"
        ),
        pytest.param({"app/run.py": _CALL, "app/public.py": "from app.greeting import *\n"}, id="star-without-name"),
        pytest.param(
            {
                "app/web.py": _CALL,
                "app/worker.py": "from app import web\n\ngetattr(web, action)('Sara')\n",
            },
            id="module-object-of-direct-importer",
        ),
        pytest.param(
            {
                "app/web.py": _CALL,
                "app/worker.py": "from app.web import *\n\nglobals()[action]('Sara')\n",
            },
            id="wildcard-from-direct-importer",
        ),
        pytest.param({"app/run.py": _CALL + "globals()[action]('Sara')\n"}, id="dynamic-lookup-in-direct-importer"),
        pytest.param(
            {
                "app/run.py": _CALL,
                "app/compat.py": "from app import greeting as words\n",
                "app/dynamic.py": "from app.compat import words\ngetattr(words, attribute)('Omar')\n",
            },
            id="module-alias-reexport",
        ),
        *(
            pytest.param({"app/run.py": _CALL, **files}, id=f"module-escape-{name}")
            for name, files in {
                "relative-star": {
                    "app/__init__.py": "from .greeting import *\n",
                    "cli.py": "import app\n\ngetattr(app, action)('Omar')\n",
                },
                "parent-star": {"app/api/cmd.py": "from ..greeting import *\n\nglobals()[action]('Omar')\n"},
                "star-from-an-importer": {"app/cmd.py": "from .run import *\n\nglobals()[action]('Omar')\n"},
                "plugin-list": {"app/settings.py": "PLUGINS = ['.greeting', '.words']\n"},
                "renamed-importer": {
                    "app/load.py": "from importlib import import_module as load\n\nload('.greeting', __package__)\n"
                },
                "run-module": {"app/load.py": "run_module(f'{__package__}.greeting')\n"},
                "test-helper": {
                    "tests/helpers.py": _CALL,
                    "tests/test_a.py": "from tests import helpers\n\ngetattr(helpers, action)('Omar')\n",
                },
                "test-helper-named-like-a-test": {
                    "tests/test_utils.py": _CALL,
                    "tests/test_a.py": "from tests import test_utils\n\ngetattr(test_utils, action)('Omar')\n",
                },
                "test-helper-with-the-module": {
                    "tests/helpers.py": "from app import greeting\n",
                    "tests/test_a.py": "from tests.helpers import greeting\n\ngetattr(greeting, action)('Omar')\n",
                },
                "named-like-a-test": {
                    "app/ab_testing.py": _CALL,
                    "app/other.py": "from app import ab_testing\n\ngetattr(ab_testing, action)('Omar')\n",
                },
                "no-space-after-the-dot": {
                    "app/load.py": "from .import (\n    greeting,\n)\n\ngetattr(greeting, action)('Omar')\n"
                },
                "no-space-before-the-dot": {
                    "app/load.py": "from. import (\n    greeting,\n)\n\ngetattr(greeting, action)('Omar')\n"
                },
                "continued-relative-import": {
                    "app/load.py": "from . \\\n import (\n    greeting,\n)\n\ngetattr(greeting, action)('Omar')\n"
                },
                "continued-import": {
                    "tools/load.py": "import words, \\\n    greeting\n\ngetattr(greeting, action)('Omar')\n"
                },
                "renamed-package": {"load.py": "import app as a\n\ngetattr(a.greeting, action)('Omar')\n"},
                "test-with-namespace-access": {
                    "tests/test_a.py": "from app import greeting\n\nvars()['greeting'].words\n"
                },
            }.items()
        ),
        pytest.param(
            {"app/run.py": _CALL, "tools/load.py": "import greeting\n\ngetattr(greeting, action)('Omar')\n"},
            id="module-imported-without-its-package",
        ),
        pytest.param(
            {
                "app/run.py": _CALL,
                "tools/load.py": "from app import (\n    words,\n    greeting,\n)\n\ngetattr(greeting, action)('Omar')\n",
            },
            id="module-object-on-its-own-line",
        ),
        pytest.param(
            {
                "app/run.py": _CALL,
                "app/load.py": "from . import words, greeting\n\ngetattr(greeting, action)('Omar')\n",
            },
            id="module-object-from-a-relative-import",
        ),
        pytest.param(
            {
                "app/run.py": _CALL,
                "tests/test_run.py": "from app import greeting\n\ngetattr(greeting, action)('Omar')\n",
            },
            id="test-looks-a-member-up",
        ),
        pytest.param(
            {"app/run.py": _CALL, "tests/test_run.py": "from app import greeting\n\nrun_all(greeting)\n"},
            id="test-passes-the-module-on",
        ),
        pytest.param(
            {"app/run.py": _CALL, "tests/test_run.py": "import app.greeting\n\nrun_all(app.greeting)\n"},
            id="test-passes-the-dotted-module-on",
        ),
        pytest.param(
            {
                "app/run.py": _CALL,
                "app/greeting.py": "import fire\n" + _GREET + "\nfire.Fire()\n",
            },
            id="module-cli-registration",
        ),
        pytest.param({"app/run.py": _CALL, "app/py.typed": ""}, id="typed-library"),
        pytest.param({"app/run.py": _CALL, "setup.cfg": "[metadata]\nname = fixture\n"}, id="setup-cfg"),
        pytest.param(
            {"app/run.py": _CALL, "tools/deploy.ts": "run('python', 'from app.greeting import greet; greet(1)')\n"},
            id="embedded-in-typescript",
        ),
        pytest.param({"app/run.py": _CALL, "tools/deploy.py": 'run(input=b"greet(1)")\n'}, id="embedded-bytes"),
        pytest.param({"app/run.py": _CALL, "docs/usage.md": "# Call ‘greet’\n"}, id="unicode-punctuation-heading"),
        pytest.param(
            {"app/run.py": _CALL, "app/local.py": "from app.greeting import greｅt\n\ngreｅt('Omar')\n"},
            id="normalized-python-identifier",
        ),
        pytest.param(
            {
                "app/run.py": _CALL,
                "app/hooks.py": (
                    "from importlib import import_module\n"
                    "hooks = import_module('.greeting', __package__)\n"
                    "getattr(hooks, action)('Omar')\n"
                ),
            },
            id="relative-dynamic-import",
        ),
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
        pytest.param({"app/greeting.py": _OWN + "greet('Omar')\n", "app/run.py": _CALL}, id="own-call-omits-it"),
        pytest.param({"app/run.py": _CALL, "tests/test_run.py": _IMPORT + "greet('Omar')\n"}, id="test-omits-it"),
        pytest.param({"tests/test_run.py": _CALL}, id="called-in-tests-only"),
        pytest.param({"testing/run.py": _CALL}, id="called-in-test-support-only"),
        pytest.param({"app/run.py": _CALL + "greet(*names)\n"}, id="unpacked-arguments"),
        pytest.param({"app/run.py": _CALL + "greet('Omar', **options)\n"}, id="unpacked-keywords"),
        pytest.param({"app/run.py": _CALL + "greet('Omar', 'dry', 1)\n"}, id="too-many-arguments"),
        pytest.param({"app/run.py": _CALL + "map(greet, names)\n"}, id="passed-as-a-value"),
        pytest.param({"app/greeting.py": _OWN + "map(greet, names)\n", "app/run.py": _CALL}, id="own-value"),
        pytest.param({"app/run.py": _CALL + "partial(greet, 'Omar', 'dry')\n"}, id="partial"),
        pytest.param({"app/run.py": _CALL + "@greet\ndef run(): ...\n"}, id="used-as-a-decorator"),
        pytest.param(
            {"app/run.py": "from app import greeting\n\ngreeting.greet('Omar', 'dry')\nmap(greeting.greet, names)\n"},
            id="member-value",
        ),
        pytest.param({"app/run.py": _CALL + "patch('app.greeting.greet')\n"}, id="string"),
        pytest.param({"app/run.py": _CALL, "app/other.py": "run('\\ngreet(1)')\n"}, id="string-after-an-escape"),
        pytest.param({"app/greeting.py": _OWN + "HOOK = 'greet'\n", "app/run.py": _CALL}, id="own-string"),
        pytest.param({"app/greeting.py": "__all__ = ['greet']\n" + _OWN, "app/run.py": _CALL}, id="own-exports"),
        pytest.param({"app/greeting.py": _OWN + "globals()[name]()\n", "app/run.py": _CALL}, id="own-dynamic-lookup"),
        pytest.param(
            {"app/greeting.py": "from app.words import *\n" + _OWN, "app/run.py": _CALL}, id="own-star-import"
        ),
        pytest.param({"app/greeting.py": _OWN + _GREET, "app/run.py": _CALL}, id="defined-twice"),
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
        pytest.param({"app/greeting.py": "@cache\n" + _OWN, "app/run.py": _CALL}, id="decorated"),
        pytest.param(
            {"app/greeting.py": _OWN.replace("greet(name", "greet[T](name"), "app/run.py": _CALL}, id="generic"
        ),
        pytest.param(
            {"app/greeting.py": _OWN.replace("'kind'", "'kind', *rest"), "app/run.py": _CALL}, id="rest-arguments"
        ),
        pytest.param(
            {"app/greeting.py": _OWN.replace("'kind'", "'kind', **rest"), "app/run.py": _CALL}, id="rest-keywords"
        ),
        pytest.param(
            {"app/greeting.py": "if flag:\n    " + _GREET.replace("\n    ", "\n        "), "app/run.py": _CALL},
            id="conditional-definition",
        ),
        pytest.param({"app/greeting.py": _OWN.replace("greet", "main")}, id="main"),
        pytest.param(
            {"app/greeting.py": "# Code generated by a tool. DO NOT EDIT.\n" + _OWN, "app/run.py": _CALL},
            id="generated",
        ),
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


def test_does_not_use_a_caller_from_a_different_lexical_scope(tmp_path: Path) -> None:
    files = {
        "app/sorting.py": "def sorted(items, *, reverse=False):\n    return list(items)\n",
        "app/run.py": (
            "def load():\n    from app.sorting import sorted\n\n"
            "def run(items):\n    return sorted(items, reverse=True)\n"
        ),
    }
    assert _check(tmp_path, files, path="app/sorting.py") == []


def test_does_not_own_a_standard_library_import_by_suffix(tmp_path: Path) -> None:
    files = {
        "app/email/utils.py": "def formataddr(pair, charset='utf-8'):\n    return pair, charset\n",
        "run.py": "from email.utils import formataddr\n\nformataddr(pair, charset='ascii')\n",
    }
    assert _check(tmp_path, files, path="app/email/utils.py") == []


def test_keeps_a_default_when_a_tracked_python_link_cannot_be_scanned(tmp_path: Path) -> None:
    files = {
        "app/run.py": _CALL,
        ".gitignore": "local/\n",
        "local/caller.py": _IMPORT + "greet('Omar')\n",
    }
    assert len(_check(tmp_path, files)) == 1
    (tmp_path / "app/linked.py").symlink_to("../local/caller.py")
    subprocess.run(["git", "-C", str(tmp_path), "add", "app/linked.py"], check=True)

    assert analyze([_RULE], [tmp_path / "app/greeting.py"]) == []


def test_reads_a_caller_in_a_folder_with_brackets(tmp_path: Path) -> None:
    files = {"app/[draft-2]/demo.py": _CALL, "app/other.py": "demo = 1\n"}
    assert len(_check(tmp_path, files)) == 1


def test_silent_without_the_project(tmp_path: Path) -> None:
    assert len(_check(tmp_path, {"app/run.py": _CALL})) == 1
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
        "Visible repository callers of `greet` always pass `tone`. "
        "Require explicit arguments if the function has no external callers."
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
        pytest.param(
            {"app/other.py": "from app.greeting9 import greｅt9\n\ngreｅt9('Sara')\n"}, 9, id="normalized-identifier"
        ),
        pytest.param({"docs/usage.md": "greet9(name)\n"}, 9, id="documentation"),
    ],
)
def test_a_run_over_many_files_finds_the_same_callers(tmp_path: Path, files: dict[str, str], count: int) -> None:
    modules = {f"app/greeting{number}.py": _GREET.replace("greet", f"greet{number}") for number in range(10)}
    calls = "".join(
        f"from app.greeting{number} import greet{number}\n\ngreet{number}('Omar', 'dry')\n" for number in range(10)
    )
    modules["app/greeting7.py"] = modules["app/greeting7.py"].replace("def ", "def \\\n", 1)
    modules["app/greeting8.py"] = "\ufeff" + modules["app/greeting8.py"]
    modules["app/greeting9.py"] = "# source\r" + modules["app/greeting9.py"].replace("\n", "\r")
    _check(tmp_path, {**modules, "app/run.py": calls, **files})
    assert len(analyze([_RULE], [tmp_path / name for name in modules])) == count
