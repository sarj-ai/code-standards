import importlib
from pathlib import Path
import sys

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_stdlib_newer_than_target import (
    ADDED_IN,
    ADDED_MODULE_IN,
    NoStdlibNewerThanTarget,
)


def _reported(root: Path, source: str, *, requires: str | None = ">=3.10") -> list[tuple[int, str]]:
    declaration = f'requires-python = "{requires}"\n' if requires is not None else ""
    (root / "pyproject.toml").write_text(f'[project]\nname = "client"\nversion = "1"\n{declaration}', encoding="utf-8")
    path = root / "client.py"
    path.write_text(source, encoding="utf-8")
    return [(finding.line, finding.message.split("`")[1]) for finding in NoStdlibNewerThanTarget().check(path, source)]


def test_documented_examples() -> None:
    verify_native_rule(NoStdlibNewerThanTarget, analyze)


def test_every_listed_name_exists_in_the_running_python(subtests: pytest.Subtests) -> None:
    assert sys.version_info >= (3, max(ADDED_IN.values()))
    for module in ADDED_MODULE_IN:
        with subtests.test(module):
            assert importlib.import_module(module)
    for name in ADDED_IN:
        module, _, attribute = name.rpartition(".")
        with subtests.test(name):
            assert attribute in dir(importlib.import_module(module))


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("import asyncio\nasyncio.timeout(1)\n", [(2, "asyncio.timeout")], id="attribute"),
        pytest.param("import asyncio as aio\naio.TaskGroup()\n", [(2, "asyncio.TaskGroup")], id="module-alias"),
        pytest.param("from datetime import UTC as Z\n", [(1, "datetime.UTC")], id="renamed-import"),
        pytest.param("import tomllib\ntomllib.loads('')\n", [(1, "tomllib")], id="module"),
        pytest.param("from compression import zstd\n", [(1, "compression")], id="submodule"),
        pytest.param("raise ExceptionGroup('a', [])\n", [(1, "ExceptionGroup")], id="builtin"),
        pytest.param(
            "import asyncio\nasyncio.timeout(1)\nasyncio.timeout(2)\n", [(2, "asyncio.timeout")], id="once-per-file"
        ),
        pytest.param(
            "import typing\ndef stop() -> typing.Never: ...\n", [(2, "typing.Never")], id="annotation-that-is-evaluated"
        ),
        pytest.param(
            "try:\n    from typing import Never\nexcept ValueError:\n    pass\n",
            [(2, "typing.Never")],
            id="other-error",
        ),
    ],
)
def test_a_name_the_oldest_python_lacks_is_reported(
    tmp_path: Path, source: str, expected: list[tuple[int, str]]
) -> None:
    assert _reported(tmp_path, source) == expected


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("from typing_extensions import Never\n", id="backport"),
        pytest.param("import sys\nif sys.version_info >= (3, 11):\n    from typing import Never\n", id="version-check"),
        pytest.param("try:\n    import tomllib\nexcept ImportError:\n    tomllib = None\n", id="import-fallback"),
        pytest.param(
            "try:\n    from typing_extensions import Self\nexcept ModuleNotFoundError:\n    from typing import Self\n",
            id="fallback-in-handler",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from typing import Never\n", id="type-checking"
        ),
        pytest.param("import asyncio\nif hasattr(asyncio, 'timeout'):\n    asyncio.timeout(1)\n", id="hasattr"),
        pytest.param(
            "from __future__ import annotations\nimport typing\ndef stop() -> typing.Never: ...\n", id="lazy-annotation"
        ),
        pytest.param("class ExceptionGroup(Exception): ...\nraise ExceptionGroup\n", id="own-class"),
        pytest.param("class asyncio:\n    timeout = 1\nasyncio.timeout\n", id="own-namespace"),
        pytest.param("from .typing import Never\n", id="relative-module"),
    ],
)
def test_a_name_that_is_handled_or_not_from_the_library_is_accepted(tmp_path: Path, source: str) -> None:
    assert _reported(tmp_path, source) == []


def test_a_failure_that_nothing_handles_is_reported(tmp_path: Path, subtests: pytest.Subtests) -> None:
    failing = {
        "broad handler": "try:\n    asyncio.timeout(1)\nexcept Exception:\n    pass\n",
        "bare handler": "try:\n    asyncio.timeout(1)\nexcept:\n    pass\n",
        "import error for a lookup": "try:\n    asyncio.timeout(1)\nexcept ImportError:\n    pass\n",
        "else": "try:\n    pass\nexcept AttributeError:\n    pass\nelse:\n    asyncio.timeout(1)\n",
        "finally": "try:\n    pass\nexcept AttributeError:\n    pass\nfinally:\n    asyncio.timeout(1)\n",
        "called later": "try:\n    def f(): asyncio.timeout(1)\nexcept AttributeError:\n    pass\n",
        "other probe": "if hasattr(asyncio, 'run'):\n    asyncio.timeout(1)\n",
        "class annotation": "class C:\n    x: asyncio.timeout\n",
    }
    for case, source in failing.items():
        with subtests.test(case):
            assert [name for _, name in _reported(tmp_path, f"import asyncio\n{source}")] == ["asyncio.timeout"]


def test_a_name_that_is_guarded_or_never_evaluated_is_accepted(tmp_path: Path, subtests: pytest.Subtests) -> None:
    working = {
        "suppress": "import contextlib\nwith contextlib.suppress(ImportError):\n    import tomllib\n",
        "qualified error": "import builtins\ntry:\n    import tomllib\nexcept builtins.ImportError:\n    pass\n",
        "lookup error": "import asyncio\ntry:\n    asyncio.timeout\nexcept AttributeError:\n    pass\n",
        "early return": "import asyncio\ndef f():\n    if not hasattr(asyncio, 'timeout'): return\n    asyncio.timeout(1)\n",
        "hexversion": "import sys\nif sys.hexversion >= 0x030B0000:\n    import tomllib\n",
        "assigned": "import datetime\ndatetime.UTC = datetime.timezone.utc\nprint(datetime.UTC)\n",
        "not type checking": "if not TYPE_CHECKING:\n    pass\nelse:\n    import tomllib\n",
        "variable in function": "import typing\ndef f():\n    x: typing.Never\n",
        "type alias": "import typing\ntype X = typing.ReadOnly[int]\n",
        "type parameter": "import typing\ndef f[T: typing.ReadOnly[int]](x: T): ...\n",
    }
    for case, source in working.items():
        with subtests.test(case):
            assert _reported(tmp_path, source) == []


def test_a_project_module_with_the_same_name_is_accepted(tmp_path: Path) -> None:
    (tmp_path / "compression").mkdir()
    assert _reported(tmp_path, "from compression import squash\n") == []


def test_stubs_are_left_alone(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "c"\nrequires-python = ">=3.10"\n', encoding="utf-8")
    assert NoStdlibNewerThanTarget().check(tmp_path / "client.pyi", "from typing import Never\n") == []


def test_inline_script_metadata_is_left_alone(tmp_path: Path) -> None:
    script = '# /// script\n# requires-python = ">=3.14"\n# ///\nfrom typing import Never\n'
    assert _reported(tmp_path, script) == []


@pytest.mark.parametrize(
    ("requires", "found"),
    [(">=3.11", 1), (">=3.11,<3.12", 1), (">=3.12", 0), ("==3.14.*", 0), (None, 0), ("not a version", 0)],
)
def test_the_declared_range_decides(tmp_path: Path, requires: str | None, found: int) -> None:
    source = "from typing import Never, override\n"
    assert _reported(tmp_path, source, requires=requires) == [(1, "typing.override")] * found
