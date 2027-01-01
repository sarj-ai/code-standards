from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_discarded_validation_result import NoDiscardedValidationResult


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


_RULE = NoDiscardedValidationResult.id
_REFRESH = "def refresh(token: str) -> bool:\n    save(token)\n    return token.isdigit()\n"
_RESULT = "return token.isdigit()"
_ASYNC = "async " + _REFRESH
_IMPORT = "from app.client import refresh\n\n"
_CALL = _IMPORT + "refresh('a')\n"
_AWAIT = _IMPORT + "async def run() -> None:\n    await refresh('a')\n"
_APPLICATION = "[project]\nname = 'fixture'\nversion = '0.1.0'\n"
_WARNED = [
    "app/client.py: warning: No caller in the repository reads the value `refresh` returns; act on it, or return None"
]


def _check(root: Path, files: Mapping[str, str]) -> list[str]:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    written = {"pyproject.toml": _APPLICATION, "app/client.py": _REFRESH, **files}
    for name, source in written.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(source, encoding="utf-8")
    paths = [root / name for name in written if name.endswith((".py", ".pyi"))]
    return [
        f"{finding.path.relative_to(root).as_posix()}: {finding.severity}: {finding.message}"
        for finding in analyze([_RULE], paths)
    ]


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({"app/run.py": _CALL}, id="import"),
        pytest.param({"app/client.py": _REFRESH + "\n\nrefresh('a')\n"}, id="own-module"),
        pytest.param({"app/client.py": _ASYNC, "app/run.py": _AWAIT}, id="awaited"),
        pytest.param({"app/run.py": "from app import client\n\nclient.refresh('a')\n"}, id="module-member"),
        pytest.param(
            {"app/run.py": _CALL, "app/main.py": "from app import run\n\nrun.start()\n"}, id="importer-held-as-a-module"
        ),
        pytest.param({"app/run.py": "from . import client as tokens\n\ntokens.refresh('a')\n"}, id="renamed-module"),
        pytest.param(
            {
                "app/client.py": _ASYNC.replace("save(token)", "sent = await post(token)").replace(
                    _RESULT, "return len(sent.all())"
                ),
                "app/run.py": _AWAIT,
            },
            id="works-the-result-out-after-an-await",
        ),
        pytest.param({"app/run.py": _CALL, "tests/test_run.py": _CALL}, id="test-drops-it-too"),
        pytest.param({"app/run.py": _CALL + "if ready:\n    refresh('b')\n"}, id="several-calls"),
        pytest.param({"app/run.py": "from client import refresh\n\nrefresh('a')\n"}, id="script-folder"),
        pytest.param(
            {"pyproject.toml": "[tool.ruff]\nline-length = 100\n", "app/run.py": _CALL}, id="no-project-around-it"
        ),
        pytest.param(
            {"app/client.py": _REFRESH.replace("token: str", "token: str, tone: str = 'kind'"), "app/run.py": _CALL},
            id="has-a-default",
        ),
        pytest.param(
            {"app/client.py": _REFRESH.replace("save(token)", "settings.token = token"), "app/run.py": _CALL},
            id="writes-an-attribute",
        ),
        pytest.param(
            {"app/client.py": _REFRESH.replace("save(token)", "with lock:\n        last = token"), "app/run.py": _CALL},
            id="works-in-a-block",
        ),
        *(
            pytest.param({"app/client.py": _REFRESH.replace(_RESULT, body), "app/run.py": _CALL}, id=name)
            for name, body in {
                "two-literals": "if token:\n        return False\n    return True",
                "argument": "return token",
                "counted": "sent = 0\n    for part in token:\n        sent += post(part)\n    return sent",
                "counted-from-a-call": "sent = post(token)\n    sent += 1\n    return sent",
                "set-in-a-loop": "sent = post(token)\n    for sent in token:\n        post(sent)\n    return sent",
                "set-in-a-block": "sent = post(token)\n    with token as sent:\n        post(sent)\n    return sent",
                "true-or-none": "if not token:\n        return None\n    return True",
                "literal-or-argument": "if not token:\n        return False\n    return token",
                "part-of-a-call": "sent = post(token)\n    return sent.ok",
                "copied": "copy = token\n    post(copy)\n    return copy",
                "last-call": "return post(token)",
            }.items()
        ),
        pytest.param(
            {"app/run.py": _CALL, "app/other.py": "import json\n\nlast = json.refresh('a')\n"}, id="other-module-reads"
        ),
    ],
)
def test_reports_a_public_result_no_caller_reads(tmp_path: Path, files: dict[str, str]) -> None:
    assert _check(tmp_path, files) == _WARNED


@pytest.mark.parametrize(
    "files",
    [
        *(
            pytest.param({"app/run.py": _CALL, "app/other.py": _IMPORT + use}, id=name)
            for name, use in {
                "assigned": "last = refresh('b')\n",
                "attribute": "refresh('b').bit_length()\n",
                "condition": "if refresh('b'):\n    run()\n",
                "argument": "print(refresh('b'))\n",
                "returned": "def run() -> bool:\n    return refresh('b')\n",
                "lambda": "run(lambda: refresh('b'))\n",
                "conditional-expression": "refresh('b') if ready else None\n",
                "either-of-two": "refresh('b') or refresh('c')\n",
                "value": "run(refresh)\n",
                "renamed": "again = refresh\n",
                "unpacked-arguments": "refresh(*tokens)\n",
                "string": "run('app.client:refresh')\n",
                "method-of-the-same-name": "class Client:\n    def run(self) -> None:\n        self.refresh()\n",
            }.items()
        ),
        pytest.param({"app/run.py": _CALL, "tests/test_run.py": _IMPORT + "assert refresh('b')\n"}, id="test-reads-it"),
        pytest.param({"app/client.py": _REFRESH + "\n\nlast = refresh('b')\n", "app/run.py": _CALL}, id="own-read"),
        pytest.param({"app/client.py": _REFRESH + "\n\nHOOKS = [refresh]\n", "app/run.py": _CALL}, id="own-value"),
        pytest.param({}, id="never-called"),
        pytest.param({"tests/test_run.py": _CALL}, id="called-in-tests-only"),
        pytest.param({"app/client.py": _ASYNC, "app/run.py": _AWAIT, "app/other.py": _CALL}, id="async-without-await"),
        pytest.param(
            {
                "app/client.py": _ASYNC,
                "app/run.py": _AWAIT,
                "app/other.py": _IMPORT + "async def run() -> None:\n    await gather(refresh('a'))\n",
            },
            id="gathered",
        ),
        pytest.param(
            {"app/client.py": _ASYNC, "app/run.py": _AWAIT, "app/other.py": _IMPORT + "create_task(refresh('a'))\n"},
            id="run-as-a-task",
        ),
        pytest.param(
            {
                "app/client.py": _ASYNC,
                "app/run.py": _AWAIT,
                "app/other.py": _IMPORT + "async def run() -> bool:\n    return await refresh('a')\n",
            },
            id="awaited-and-returned",
        ),
        pytest.param({"app/run.py": _AWAIT}, id="awaits-what-a-plain-function-returns"),
        pytest.param({"app/run.py": _CALL, "app/__init__.py": "from app.client import refresh\n"}, id="reexported"),
        pytest.param(
            {"app/run.py": "from app import client\n\nclient.refresh('a')\ngetattr(client, action)('b')\n"},
            id="module-looked-up-by-name",
        ),
        pytest.param(
            {"app/run.py": "from app import client\n\nclient.refresh('a')\nrun_all(client)\n"}, id="module-passed-on"
        ),
        pytest.param(
            {"app/run.py": "from app import client\n\nclient.refresh('a')\nlast = client.refresh('b')\n"},
            id="module-member-read",
        ),
        *(
            pytest.param({"app/run.py": _CALL, **files}, id=name)
            for name, files in {
                "facade-module": {
                    "app/api.py": "from app import client\n",
                    "app/cli.py": "from app import api\n\ngetattr(api.client, action)('b')\n",
                },
                "facade-package": {
                    "app/__init__.py": "from . import client\n\nclient.start()\n",
                    "cli.py": "import app\n\ngetattr(getattr(app, module), action)('b')\n",
                },
                "package-walk": {"app/cli.py": "import app.client\n\ngetattr(getattr(app, module), action)('b')\n"},
                "module-in-a-class-body": {
                    "app/cli.py": "class Commands:\n    from app import client\n\n    def run(self, action: str) -> bool:\n        return getattr(self.client, action)('b')\n"
                },
                "module-dictionary": {"app/cli.py": "from app import client\n\nlast = client.__dict__[action]('b')\n"},
                "module-name": {"app/cli.py": "from app import client\n\nenqueue(f'{client.__name__}.{action}')\n"},
                "importer-looked-up-by-name": {
                    "app/cli.py": "from app import run\n\nlast = getattr(run, action)('b')\n"
                },
                "importer-facade": {
                    "app/api.py": "from app import run as jobs\n",
                    "app/cli.py": "from app.api import jobs\n\nlast = getattr(jobs, action)('b')\n",
                },
                "caller-looks-itself-up": {"app/other.py": _CALL + "last = globals()[action]('b')\n"},
                "star-import-looked-up": {
                    "app/other.py": "from app.client import *\n\nlast = globals()[action]('b')\n"
                },
            }.items()
        ),
        pytest.param({"app/run.py": "import words\n\nwords.refresh('a')\n"}, id="other-module-beside-it"),
        pytest.param(
            {"app/__init__.py": "", "app/run.py": "import client\n\nclient.refresh('a')\n"},
            id="installed-module-named-like-one-in-the-package",
        ),
        pytest.param(
            {"app/client.py": "", "app/json.py": _REFRESH, "app/run.py": "import json\n\njson.refresh('a')\n"},
            id="module-named-like-the-standard-library",
        ),
        pytest.param({"service/pay.py": "import client\n\nclient.refresh('a')\n"}, id="installed-module-of-that-name"),
        pytest.param(
            {"service/pay.py": "from client import refresh\n\nrefresh('a')\n"}, id="installed-function-of-that-name"
        ),
        pytest.param({"service/app/client.py": _REFRESH, "app/run.py": _CALL}, id="two-modules-fit-the-import"),
        pytest.param(
            {"app/run.py": _CALL, "pyproject.toml": _APPLICATION + "scripts.refresh = 'app.client:refresh'\n"},
            id="entry-point",
        ),
        pytest.param({"app/run.py": _CALL, "deploy.yaml": "command: [python, -m, tool, refresh]\n"}, id="yaml"),
        pytest.param({"app/run.py": _CALL, "app/py.typed": ""}, id="published"),
        pytest.param({"app/run.py": _CALL, "app/client.pyi": "def refresh(token: str) -> bool: ...\n"}, id="stub"),
        *(
            pytest.param({"app/client.py": source, "app/run.py": _CALL}, id=name)
            for name, source in {
                "no-annotation": _REFRESH.replace(" -> bool", ""),
                "none": _REFRESH.replace("-> bool", "-> None").replace(_RESULT, "return None"),
                "no-return": _REFRESH.replace("-> bool", "-> NoReturn").replace(_RESULT, "return fail()"),
                "no-value-returned": _REFRESH.replace(_RESULT, "raise NotImplementedError"),
                "generator": _REFRESH.replace("save(token)", "yield token"),
                "type-variable": _REFRESH.replace("refresh(token: str) -> bool", "refresh[T](token: T) -> T"),
                "decorated": "@command\n" + _REFRESH,
                "overloaded": "@overload\ndef refresh(token: str) -> bool: ...\n" + _REFRESH,
                "twice": _REFRESH + _REFRESH,
                "redefined-under-if": _REFRESH
                + "if fast:\n    def refresh(token: str) -> bool:\n        return False\n",
                "redefined-in-try": _REFRESH + "try:\n    from fast import refresh\nexcept ImportError:\n    pass\n",
                "rebound": _REFRESH + "refresh = trace(refresh)\n",
                "generated": "# Code generated by a tool. DO NOT EDIT.\n" + _REFRESH,
            }.items()
        ),
        *(
            pytest.param(
                {
                    "app/client.py": _REFRESH.replace("save(token)\n    return token.isdigit()", body),
                    "app/run.py": _CALL,
                },
                id=name,
            )
            for name, body in {
                "forwards": "return send(token)",
                "forwards-on-two-paths": '"""Send it."""\n    if token:\n        return send(token)\n    return send("")',
                "one-literal": "save(token)\n    return True",
                "one-literal-pair": "save(token)\n    return None, {}",
                "what-a-call-made": "sent = post(token)\n    sent.save()\n    return sent",
                "what-an-awaited-call-made": "sent: Sent = await post(token)\n    sent.save()\n    return sent",
                "what-a-call-made-first": "sent, created = post(token)\n    save(created)\n    return sent",
                "made-or-nothing": "if not token:\n        return None\n    sent = post(token)\n    sent.save()\n    return sent",
                "made-or-one-literal": "if not token:\n        return []\n    sent = post(token)\n    sent.save()\n    return sent",
                "forwards-with-prepared-arguments": "request: Request = build(token)\n    name = describe(token)\n    return post(request, name)",
                "made-in-a-handler": "try:\n        sent = post(token)\n    except OSError:\n        sent = post('')\n    return sent",
            }.items()
        ),
    ],
)
def test_silent_when_the_result_may_have_a_reader(tmp_path: Path, files: dict[str, str]) -> None:
    assert _check(tmp_path, files) == []


def test_silent_outside_a_repository(tmp_path: Path) -> None:
    for name, source in {"client.py": _REFRESH, "run.py": "from client import refresh\n\nrefresh('a')\n"}.items():
        (tmp_path / name).write_text(source, encoding="utf-8")
    assert analyze([_RULE], [tmp_path / "client.py", tmp_path / "run.py"]) == []


def test_a_dropped_validator_is_reported_at_its_call_only(tmp_path: Path) -> None:
    validator = (
        "def refresh(token: str) -> str:\n    if not token:\n        raise ValueError\n    return token + 'checked'\n"
    )

    [finding] = _check(tmp_path, {"app/client.py": validator, "app/run.py": _CALL})

    assert finding.startswith("app/run.py: error: ")
