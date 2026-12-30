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
        "field": "from store import Store\n\n\nclass App:\n    store: Store | None = None\n",
        "check": "from store import Store\n\n\ndef known(value: object) -> bool:\n    return isinstance(value, Store)\n",
        "sentence": "MESSAGE = 'Store is not open.'\n",
        "stream": "from store import Store\n\n\ndef stores() -> Iterator[dict[str, Store] | None]: ...\n",
        "exported": "from store import Store\n\n__all__ = ['Store']\n",
        "other_default": "from store import Store\n\n\ndef read(store: Store, wait: object = delay(1)) -> None: ...\n",
        "docstring": '"""Use the Store."""\n\nfrom store import Store\n',
        "same_name": "from store import Store as Store\n",
        "empty_field": "from store import Store\n\n\nclass App:\n    stores: list[Store] = []\n",
        "instance_field": "from store import Store\n\n\nclass App:\n    def __init__(self, store: Store) -> None:\n        self.store: Store = store\n",
        "types_of_others": "from store import Store\n\nKINDS = {type(route) for route in ROUTES}\n",
        "type_name": "from store import Store\n\nNAME = type(Store([])).__name__\n",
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
        "base_argument": "from store import Store\n\n\nclass Stores(dict[str, Store]):\n    pass\n",
        "passed_on": "from store import Store\n\nregister(Store)\n",
        "listed": "from store import Store\n\nPROVIDERS = [Store]\n",
        "returned": "from store import Store\n\n\ndef provider() -> type[object]:\n    return Store\n",
        "dependency_in_annotation": "from store import Store\n\n\ndef read(store: Annotated[Store, Depends()]) -> None: ...\n",
        "dependency_as_default": "from store import Store\n\n\ndef read(store: Store = Depends()) -> None: ...\n",
        "quoted_dependency": "import store\n\n\ndef read(store: 'Store' = Depends()) -> None: ...\n",
        "quoted_metadata": "def read(store: 'Annotated[Store, Depends()]') -> None: ...\n",
        "named_dependency": "from store import Store\n\n\ndef read(store: Store = INJECT) -> None: ...\n",
        "keyword_dependency": "from store import Store\n\n\ndef read(*, store: Store = INJECT) -> None: ...\n",
        "named_metadata": "from store import Store\n\n\ndef read(store: Annotated[Store, INJECT]) -> None: ...\n",
        "generic_dependency": "from store import Store\n\n\ndef read(store: Injected[Store]) -> None: ...\n",
        "renamed_metadata": "from store import Store\n\n\ndef read(store: A[Store, INJECT]) -> None: ...\n",
        "field_with_a_named_dependency": "from store import Store\n\n\nclass Params:\n    store: Store = INJECT\n",
        "type_of_an_instance": "from store import Store\n\nSTORE = Depends(type(Store([])))\n",
        "type_held_in_a_name": "from store import Store\n\nKIND = type(Store([]))\nSTORE = Depends(KIND)\n",
        "names_from_vars": "from store import Store\n\nTOOLS = [name for name in vars(Store())]\n",
        "computed_name": "from store import Store\n\n\ndef tool(name: str) -> object:\n    return getattr(Store([]), name)\n",
        "method_named_in_text": "TOOLS = ['count']\n",
        "method_of_an_instance": "from app import STORE\n\nTOOL = tool(STORE.count)\n",
        "method_replaced": "from app import STORE\n\nSTORE.count = fake\n",
    }
    for case, text in uses.items():
        with subtests.test(case):
            root = tmp_path / case
            root.mkdir()
            assert _COUNT_FIXED not in _fix(_checkout(root, other=text), _STORE)


def test_class_that_a_framework_can_read_is_left(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for case, source in {
        "decorated": _STORE.replace("class Store:", "@inject\nclass Store:"),
        "foreign_base": _STORE.replace("class Store:", "class Store(BaseTool):"),
        "metaclass": _STORE.replace("class Store:", "class Store(metaclass=Registry):"),
        "special_method": _STORE.replace("def count", "def __call__").replace("def __init__", "def __new__"),
        "passes_itself_on": f"{_STORE}\n    @classmethod\n    def dep(cls) -> object:\n        return Depends(cls)\n",
        "passes_its_type_on": f"{_STORE}\n    def dep(self) -> object:\n        return Depends(type(self))\n",
        "passes_its_type_on_by_name": f"{_STORE}\n    def dep(self) -> object:\n        return Depends(dependency=type(self))\n",
        "passes_its_class_on": f"{_STORE}\n    def dep(self) -> object:\n        return Depends(self.__class__)\n",
        "passed_on_here": f"{_STORE}\n\nSTORE = Depends(Store)\n",
    }.items():
        with subtests.test(case):
            root = tmp_path / case
            root.mkdir()
            path = _checkout(root, other="")
            path.write_text(source, encoding="utf-8")
            assert _fix(path, source) == source


def test_method_that_a_base_class_may_read_gets_a_runtime_import(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "app"\nversion = "1"\nrequires-python = ">=3.14"\n', encoding="utf-8"
    )
    source = (
        f"from typing import TYPE_CHECKING\n\nfrom tools import BaseTool\n\nif TYPE_CHECKING:\n    {_IMPORT}\n\n"
        "class Search(BaseTool):\n    def _run(self, words: list[str]) -> int:\n        return len(words)\n"
    )
    fixed = _fix(tmp_path / "app.py", source)
    assert fixed.startswith(f"{_IMPORT}\nfrom tools import BaseTool\n\n\nclass Search")
    assert "words: Sequence[str]" in fixed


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
        "vars(sys.modules['__main__'])",
        "vars(Tools)",
        "vars(type(count))",
        "importlib.__dict__",
        "importlib.import_module(name=__name__)",
    ]:
        with subtests.test(expression):
            source = f"{_IMPORT}import importlib\nimport sys\n\n\ndef other() -> object:\n    return {expression}\n\n\n{_COUNT}"
            assert _fix(tmp_path / "app.py", source) == source


def test_type_checking_import_serves_private_functions_on_python_314(tmp_path: Path, subtests: pytest.Subtests) -> None:
    head = f"from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    {_IMPORT}\n\n"
    private, private_fixed = _COUNT.replace("count", "_count"), _COUNTED.replace("count", "_count")
    for minimum, source, expected in [
        ("3.14", private, head + private_fixed),
        ("3.13", private, f"{_IMPORT}\n\n{private_fixed}"),
        ("3.14", _COUNT, f"{_IMPORT}\n\n{_COUNTED}"),
    ]:
        with subtests.test(minimum=minimum, source=source):
            (tmp_path / "pyproject.toml").write_text(
                f'[project]\nname = "app"\nversion = "1"\nrequires-python = ">={minimum}"\n', encoding="utf-8"
            )
            assert _fix(tmp_path / "app.py", head + source) == expected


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
        (f'"""Count."""\n\n\n\n{_COUNT}', f'"""Count."""\n\n\n\n{_COUNT}'),
        (f'"""Count."""\n\n\nSIZE = 1\n\n\n{_COUNT}', f'"""Count."""\n\n\nSIZE = 1\n\n\n{_COUNT}'),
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


def test_a_local_name_of_a_standard_library_caller_is_not_trusted(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for body in [
        "def use() -> object:\n    from toolkit import Thread\n\n    return Thread(target=count)\n",
        "threading.Thread = Tool\n\n\ndef use() -> object:\n    return threading.Thread(target=count)\n",
    ]:
        with subtests.test(body):
            source = f"{_IMPORT}import threading\nfrom threading import Thread\n\n\n{_COUNT}\n\n{body}"
            assert _fix(tmp_path / "app.py", source) == source


def test_method_of_a_class_with_known_bases_or_a_dataclass_is_fixed(tmp_path: Path, subtests: pytest.Subtests) -> None:
    header = f"import abc\nfrom dataclasses import dataclass\n{_IMPORT}\nfrom bases import Base, Deep\nfrom pydantic import BaseModel\n\n\n"
    bases = (
        "import abc\nfrom typing import final\n\n\nclass Base(abc.ABC):\n    size: int = 0\n\n\nclass Deep(Base): ...\n"
    )
    method = "    def count(self, items: list[str]) -> int:\n        return len(items)\n"
    heads = {
        "qualified": "class Store(abc.ABC):\n",
        "imported": "class Store(Base):\n",
        "two_levels": "class Store(Deep):\n",
        "model": "class Store(BaseModel):\n",
        "dataclass": "@dataclass\nclass Store:\n",
        "dataclass_options": "@dataclass(frozen=True, slots=True)\nclass Store(Base):\n",
    }
    for case, head in heads.items():
        with subtests.test(case):
            (tmp_path / case).mkdir()
            source = f"{header}{head}{method}"
            path = _checkout(tmp_path / case, store=source, bases=bases)
            assert _COUNT_FIXED in _fix(path, source)


def test_method_that_a_base_or_a_decorator_may_read_is_left(tmp_path: Path, subtests: pytest.Subtests) -> None:
    plain = "class Base:\n    size: int = 0\n"
    cases = {
        "foreign": ("from vendor import Base", "class Store(Base):", ""),
        "hook": (
            "from bases import Base",
            "class Store(Base):",
            "class Base:\n    def __init_subclass__(cls) -> None: ...\n",
        ),
        "keyword": ("from bases import Base", "class Store(Base):", "class Base(metaclass=Meta): ...\n"),
        "decorated": ("from bases import Base", "class Store(Base):", f"@register\n{plain}"),
        "foreign_above": (
            "from bases import Base",
            "class Store(Base):",
            "from vendor import Top\n\n\nclass Base(Top): ...\n",
        ),
        "namespace": ("from bases import Base", "class Store(Base):", f"{plain}\n\nNAMES = dir(Base)\n"),
        "signature": ("from bases import Base", "class Store(Base):", f"from inspect import signature\n\n\n{plain}"),
        "vendor_dataclass": ("from vendor import dataclass", "@dataclass\nclass Store:", ""),
    }
    for case, (statement, head, bases) in cases.items():
        with subtests.test(case):
            (tmp_path / case).mkdir()
            source = f"{_IMPORT}{statement}\n\n\n{head}\n    def count(self, items: list[str]) -> int:\n        return len(items)\n"
            path = _checkout(tmp_path / case, store=source, bases=bases)
            assert _COUNT_FIXED not in _fix(path, source)


def test_constructor_that_a_model_or_a_dataclass_describes_is_left(tmp_path: Path, subtests: pytest.Subtests) -> None:
    constructor = "    def __init__(self, names: list[str]) -> None:\n        self.size = len(names)\n"
    for case, head in {
        "model": "from pydantic import BaseModel\n\n\nclass Store(BaseModel):\n",
        "dataclass": "from dataclasses import dataclass\n\n\n@dataclass(init=False)\nclass Store:\n",
    }.items():
        with subtests.test(case):
            (tmp_path / case).mkdir()
            source = f"{_IMPORT}{head}{constructor}"
            assert _INIT_FIXED not in _fix(_checkout(tmp_path / case, store=source), source)


_COLLECTION = "from collections.abc import Collection\n\n\n"
_WANTED = f"{_COLLECTION}def wanted(ids: set[str] | None = None) -> int:\n    return len(ids) if ids else 0\n"
_FIXED = "ids: Collection[str]"


def _fix_deps(root: Path, source: str, **files: str) -> str:
    for name, text in {"deps": source, **files}.items():
        (root / f"{name}.py").write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    fixed = fix_source(root / "deps.py", source, rule_ids=[_RULE])
    assert fix_source(root / "deps.py", fixed, rule_ids=[_RULE]) == fixed
    return fixed


def test_keeps_the_set_of_a_function_that_another_file_passes_on(tmp_path: Path, subtests: pytest.Subtests) -> None:
    uses = {
        "dependency": "from deps import wanted\n\nWANTED = Depends(wanted)\n",
        "annotated": "from deps import wanted\n\ntype Wanted = Annotated[int, Depends(wanted)]\n",
        "quoted": "from deps import wanted\n\ndef read(count: 'Annotated[int, Depends(wanted)]') -> int: ...\n",
        "module": "import deps\n\nWANTED = Depends(deps.wanted)\n",
        "renamed": "from deps import wanted as wanted_ids\n\nWANTED = Depends(wanted_ids)\n",
        "by_name": "import deps\n\nWANTED = Depends(getattr(deps, 'wanted'))\n",
        "route": "from deps import wanted\n\nrouter.get('/')(wanted)\n",
        "wildcard": "from deps import *\n\nWANTED = Depends(wanted)\n",
        "computed": "import deps\n\ndeps.wanted()\nWANTED = Depends(getattr(deps, NAME))\n",
        "broken": "wanted(\n",
        "cast": "from deps import wanted\n\nWANTED = Depends(cast(Callable, wanted))\n",
        "path": "WANTED = import_from_string('deps:wanted')\n",
    }
    for case, text in uses.items():
        with subtests.test(case):
            root = tmp_path / case
            root.mkdir()
            assert _fix_deps(root, _WANTED, app=text) == _WANTED


def test_uses_a_collection_when_the_function_is_only_called(tmp_path: Path, subtests: pytest.Subtests) -> None:
    uses = {
        "nothing": "",
        "called": "from deps import wanted\n\nprint(wanted({'a'}))\n",
        "module": "import deps\n\nprint(deps.wanted({'a'}))\n",
        "exported": "from deps import wanted\n\n__all__ = ['wanted']\n",
        "sentence": "MESSAGE = 'The wanted ids are unknown.'\n",
    }
    for case, text in uses.items():
        with subtests.test(case):
            root = tmp_path / case
            root.mkdir()
            assert _FIXED in _fix_deps(root, _WANTED, app=text)


def test_constructor_follows_the_uses_of_its_class(tmp_path: Path, subtests: pytest.Subtests) -> None:
    head = f"from typing import final\n{_COLLECTION}"
    init = "    def __init__(self, ids: set[str] | None = None) -> None:\n        self.count = len(ids) if ids else 0\n"
    called = "    def __call__(self, ids: set[str] | None = None) -> int:\n        return len(ids) if ids else 0\n"
    method = "    def count(self, ids: set[str] | None = None) -> int:\n        return len(ids) if ids else 0\n"
    cases = {
        "private_injected": (f"{head}class _Wanted:\n{init}\n\nWANTED = Depends(_Wanted)\n", "", False),
        "private_built": (f"{head}class _Wanted:\n{init}\n\nWANTED = _Wanted()\n", "", True),
        "final_injected": (
            f"{head}@final\nclass Wanted:\n{init}",
            "from deps import Wanted\n\nWANTED = Depends(Wanted)\n",
            False,
        ),
        "final_built": (f"{head}@final\nclass Wanted:\n{init}", "from deps import Wanted\n\nWANTED = Wanted()\n", True),
        "instance": (f"{head}@final\nclass Wanted:\n{called}", "", False),
        "method_injected": (
            f"{head}@final\nclass Wanted:\n{method}",
            "from deps import Wanted\n\nWANTED = Depends(Wanted().count)\n",
            False,
        ),
        "method_called": (
            f"{head}@final\nclass Wanted:\n{method}",
            "from deps import Wanted\n\nWANTED = Wanted().count()\n",
            True,
        ),
    }
    for case, (source, text, is_fixed) in cases.items():
        with subtests.test(case):
            root = tmp_path / case
            root.mkdir()
            fixed = _fix_deps(root, source, app=text)
            assert (_FIXED in fixed) is is_fixed
            assert is_fixed or fixed == source


def test_private_names_count_when_another_file_takes_them(tmp_path: Path, subtests: pytest.Subtests) -> None:
    source = _WANTED.replace("wanted", "_wanted")
    uses = {
        "imported": ("from deps import _wanted\n\nWANTED = Depends(_wanted)\n", False),
        "module": ("import deps\n\nWANTED = Depends(deps._wanted)\n", False),
        "called": ("from deps import _wanted\n\nprint(_wanted({'a'}))\n", True),
        "own_name": ("def _wanted() -> int: ...\n\n\nWANTED = Depends(_wanted)\n", True),
        "own_method": ("class Other:\n    def run(self) -> None:\n        start(self._wanted)\n", True),
    }
    for case, (text, is_fixed) in uses.items():
        with subtests.test(case):
            root = tmp_path / case
            root.mkdir()
            assert (_FIXED in _fix_deps(root, source, app=text)) is is_fixed


def test_other_containers_need_no_search(tmp_path: Path) -> None:
    source = f"{_IMPORT}\n\ndef counted(ids: list[str]) -> int:\n    return len(ids)\n"
    assert "ids: Sequence[str]" in fix_source(tmp_path / "deps.py", source, rule_ids=[_RULE])
