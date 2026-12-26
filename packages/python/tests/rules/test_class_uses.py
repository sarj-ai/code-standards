from pathlib import Path
import subprocess

import pytest

from sarj_python_lint.autofix import fix_source


_RULE = "prefer-read-only-container-parameter"
_COUNT = "def count(items: list[str]) -> int:\n    return len(items)\n"
_COUNTED = "def count(items: Sequence[str]) -> int:\n    return len(items)\n"
_IMPORT = "from collections.abc import Sequence\n"
_STORE = f"""\
{_IMPORT}

class Store:
    def __init__(self, names: list[str]) -> None:
        self.size = len(names)

    def count(self, items: list[str]) -> int:
        return len(items)
"""
_COUNT_FIXED = "def count(self, items: Sequence[str])"
_INIT_FIXED = "def __init__(self, names: Sequence[str])"


def _checkout(root: Path, **files: str) -> Path:
    for name, text in {"store": _STORE, **files}.items():
        (root / f"{name}.py").write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    return root / "store.py"


def _fix(path: Path, source: str) -> str:
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed
    return fixed


def test_public_class_is_fixed_when_other_files_only_use_it(tmp_path: Path, subtests: pytest.Subtests) -> None:
    uses = {
        "nothing": "",
        "calls": "from store import Store\n\n\ndef run(store: Store) -> int:\n    return store.count(['a'])\n",
        "container": "from store import Store\n\n\nclass Stores(dict[str, Store]):\n    pass\n",
        "check": "from store import Store\n\n\ndef known(value: object) -> bool:\n    return isinstance(value, Store)\n",
        "same_name": "from store import Store as Store\n",
        "built": "from store import Store\n\nSTORE = Store([])\n",
    }
    for case, text in uses.items():
        with subtests.test(case):
            root = tmp_path / case
            root.mkdir()
            fixed = _fix(_checkout(root, other=text), _STORE)
            assert _COUNT_FIXED in fixed
            assert _INIT_FIXED in fixed


def test_public_class_is_left_when_another_file_can_depend_on_the_parameter(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    uses = {
        "subclass": "from store import Store\n\n\nclass Child(Store):\n    pass\n",
        "subclass_through_module": "import store\n\n\nclass Child(store.Store):\n    pass\n",
        "generic_subclass": "from store import Store\n\n\nclass Child(Store[int]):\n    pass\n",
        "mixin_factory": "from store import Store\n\n\nclass Child(mixed(Store)):\n    pass\n",
        "import_alias": "from store import Store as Base\n",
        "assigned_alias": "from store import Store\n\nBase = Store\n",
        "conditional_alias": "from store import Store\n\nBase = Store if FAST else object\n",
        "type_alias": "from store import Store\n\ntype Base = Store\n",
        "method_as_a_value": "from store import Store\n\n\ndef tools(store: Store) -> list[object]:\n    return [store.count]\n",
        "unreadable": "class Store(\n",
    }
    for case, text in uses.items():
        with subtests.test(case):
            root = tmp_path / case
            root.mkdir()
            assert _COUNT_FIXED not in _fix(_checkout(root, other=text), _STORE)


def test_constructor_is_left_when_the_class_is_passed_on(tmp_path: Path) -> None:
    path = _checkout(tmp_path, other="from store import Store\n\nSTORE = Depends(Store)\n")
    fixed = _fix(path, _STORE)
    assert _INIT_FIXED not in fixed
    assert _COUNT_FIXED in fixed


def test_expressions_that_cannot_rebind_a_name_do_not_stop_the_fixer(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for body in [
        "def fields(record: object) -> dict[str, object]:\n    return dict(vars(record))\n",
        "def load() -> object:\n    return importlib.import_module('websockets')\n",
        "def forget(name: str) -> object:\n    return sys.modules[name]\n",
        "class _Token:\n    def __post_init__(self) -> None:\n        object.__setattr__(self, 'size', 1)\n",
        "def state(record: object) -> object:\n    return record.__dict__['size']\n",
    ]:
        with subtests.test(body):
            source = f"{_IMPORT}import importlib\nimport sys\n\n\n{body}\n\n{_COUNT}"
            assert _fix(tmp_path / "app.py", source) == source.replace(_COUNT, _COUNTED)


def test_expressions_that_can_rebind_a_name_stop_the_fixer(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for expression in [
        "globals()",
        "vars()",
        "eval('1')",
        "exec('list = tuple')",
        "importlib.import_module(__name__)",
        "sys.modules[__name__]",
        "sys.modules.copy()",
        "sys._getframe()",
        "run(vars)",
        "count.__globals__",
    ]:
        with subtests.test(expression):
            source = f"{_IMPORT}import importlib\nimport sys\n\n\ndef other() -> object:\n    return {expression}\n\n\n{_COUNT}"
            assert _fix(tmp_path / "app.py", source) == source


def test_type_checking_import_serves_private_functions_on_python_314(tmp_path: Path, subtests: pytest.Subtests) -> None:
    head = f"from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    {_IMPORT}\n\n"
    private, private_fixed = _COUNT.replace("count", "_count"), _COUNTED.replace("count", "_count")
    for minimum, source, expected in [
        ("3.14", private, private_fixed),
        ("3.13", private, private),
        ("3.14", _COUNT, _COUNT),
    ]:
        with subtests.test(minimum=minimum, source=source):
            (tmp_path / "pyproject.toml").write_text(
                f'[project]\nname = "app"\nversion = "1"\nrequires-python = ">={minimum}"\n', encoding="utf-8"
            )
            assert _fix(tmp_path / "app.py", head + source) == head + expected


def test_module_without_imports_gets_its_first_import(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for source, expected in [
        (_COUNT, f"{_IMPORT}\n\n{_COUNTED}"),
        (f'"""Count."""\n\n\n{_COUNT}', f'"""Count."""\n\n{_IMPORT}\n\n{_COUNTED}'),
        (f'"""Count.\n\nMore.\n"""\n\n\n{_COUNT}', f'"""Count.\n\nMore.\n"""\n\n{_IMPORT}\n\n{_COUNTED}'),
        (_COUNT.replace("\n", "\r\n"), f"{_IMPORT}\n\n{_COUNTED}".replace("\n", "\r\n")),
        (f"@final\n{_COUNT}", f"@final\n{_COUNT}"),
        (f"# Counting.\n{_COUNT}", f"# Counting.\n{_COUNT}"),
        (f"#!/usr/bin/env python\n\n\n{_COUNT}", f"#!/usr/bin/env python\n\n\n{_COUNT}"),
        (f'"""Count."""\n\n# Counting.\n\n{_COUNT}', f'"""Count."""\n\n# Counting.\n\n{_COUNT}'),
        (f'"""Count."""; SIZE = 1\n\n\n{_COUNT}', f'"""Count."""; SIZE = 1\n\n\n{_COUNT}'),
        (f"SIZE = 1\n\n\n{_COUNT}", f"SIZE = 1\n\n\n{_COUNT}"),
    ]:
        with subtests.test(source):
            assert _fix(tmp_path / "app.py", source) == expected


def test_functions_handed_to_a_standard_library_caller_are_fixed(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for use, is_fixed in [
        ("json.loads('{}', object_pairs_hook=count)", True),
        ("asyncio.to_thread(count, ['a'])", True),
        ("threading.Thread(target=count, args=(['a'],))", True),
        ("json.loads('{}', object_hook=count)", False),
        ("asyncio.to_thread(run, count)", False),
        ("run(count)", False),
        ("tool(target=count)", False),
    ]:
        with subtests.test(use):
            source = f"import asyncio\n{_IMPORT}import json\nimport threading\n\n\n{_COUNT}\n\ndef use() -> object:\n    return {use}\n"
            assert _fix(tmp_path / "app.py", source) == (source.replace(_COUNT, _COUNTED) if is_fixed else source)
