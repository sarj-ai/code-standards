import ast
from collections.abc import Mapping, Sequence
import json
from pathlib import Path
import subprocess

import pytest

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules._declared_types import DeclaredTypes, KnownType


_LOOKUP = "no-check-then-subscript"
_CONSTANT = "prefer-read-only-mapping-constant"
_KNOWN: Mapping[str, str] = {
    "text": "'a'",
    "parameter": "name",
    "text method": "name.strip().lower()",
    "split item": "name.split(':')[0]",
    "loop over tuple": "[x for x in ('a', 'b')][0]",
    "loop over declared sequence": "[x for x in names][0]",
    "loop over keys": "[x for x in table][0]",
    "loop over items": "[x for x, _ in table.items()][0]",
    "enumerated": "[x for _, x in enumerate(names)][0]",
    "zipped": "[x for x, _ in zip(names, table)][0]",
    "sorted": "sorted(names)[0]",
    "starred list": "['a', *names][0]",
    "field": "row.title",
    "inherited field": "row.base",
    "property": "row.label",
    "attribute set in init": "row.kept",
    "method result": "row.text()",
    "function result": "plain()",
    "awaited result": "await waited()",
    "module constant": "NAME",
    "alias": "aliased",
    "mapping value": "table[name]",
    "choice": "name if row else 'b'",
    "bound twice alike": "twice",
}
_UNKNOWN: Mapping[str, str] = {
    "unannotated parameter": "raw",
    "optional": "maybe",
    "bound twice": "mixed",
    "changed in place": "added",
    "global name": "SHARED",
    "decorated function": "wrapped()",
    "coroutine": "waited()",
    "starred parameters": "rest",
    "unpacked pair": "[x for x, _ in names][0]",
    "own class named str": "shadowed",
    "deleted": "gone",
}
_MODULE = """\
from collections.abc import Mapping, Sequence
from typing import Final

type Alias = str
NAME: Final = "a"
SHARED: str = "a"


def reset() -> None:
    global SHARED
    SHARED = "b"


class Base:
    base: str


class Row(Base):
    title: str

    def __init__(self) -> None:
        self.kept: str = "a"

    @property
    def label(self) -> str: ...

    def text(self) -> str: ...


class Own:
    str: int

    def read(self, value: str) -> None: ...


def plain() -> str: ...


@decorate
def wrapped() -> str: ...


async def waited() -> str: ...


async def read(
    name: str, names: Sequence[str], table: Mapping[str, str], row: Row, aliased: Alias, maybe: str | None, raw, *rest: str
):
    twice = "a"
    twice = name
    mixed = "a"
    mixed = 1
    added = "a"
    added += name
    shadowed = Own().str
    gone = "a"
    del gone
    return EXPRESSION
"""


def _type(source: str) -> KnownType | None:
    context = PythonFileContext(Path("app/read.py"), source)
    returned = context.nodes(ast.Return)[-1].value
    assert returned is not None
    return DeclaredTypes(context).of(returned)


def test_types_that_the_file_declares(subtests: pytest.Subtests) -> None:
    for case, expression in _KNOWN.items():
        with subtests.test(case=case):
            assert _type(_MODULE.replace("EXPRESSION", expression)) == KnownType("str")


def test_types_that_the_file_leaves_open(subtests: pytest.Subtests) -> None:
    for case, expression in _UNKNOWN.items():
        with subtests.test(case=case):
            assert _type(_MODULE.replace("EXPRESSION", expression)) != KnownType("str")


_HEAD = "from collections.abc import Mapping\n\n\n"
_FIXED_LOOKUPS: Mapping[str, Sequence[str]] = {
    "two reads": (
        "def f(d: dict[str, int], k: str) -> int:\n    if k in d:\n        return d[k] + d[k]\n    return 0\n",
        "def f(d: dict[str, int], k: str) -> int:\n    if (value := d.get(k)) is not None:\n        return value + value\n    return 0\n",
    ),
    "elif": (
        "def f(d: dict[str, int], k: str) -> int:\n    if not k:\n        return 1\n    elif k in d:\n        return d[k]\n    return 0\n",
        "def f(d: dict[str, int], k: str) -> int:\n    if not k:\n        return 1\n    elif (value := d.get(k)) is not None:\n        return value\n    return 0\n",
    ),
    "nested": (
        "def f(d: dict[str, int], e: dict[str, int], k: str) -> int:\n    if k in d:\n        if k in e:\n            return d[k] + e[k]\n    return 0\n",
        "def f(d: dict[str, int], e: dict[str, int], k: str) -> int:\n    if (value := d.get(k)) is not None:\n        if (found := e.get(k)) is not None:\n            return value + found\n    return 0\n",
    ),
    "after other text": (
        "def f(d: dict[str, int], k: str) -> str:\n    if k in d:\n        return join('سلام', d[k])\n    return ''\n",
        "def f(d: dict[str, int], k: str) -> str:\n    if (value := d.get(k)) is not None:\n        return join('سلام', value)\n    return ''\n",
    ),
    "logged first": (
        "def f(d: dict[str, int], k: str) -> int:\n    if k in d:\n        logger.debug('hit')\n        return d[k]\n    return 0\n",
        "def f(d: dict[str, int], k: str) -> int:\n    if (value := d.get(k)) is not None:\n        logger.debug('hit')\n        return value\n    return 0\n",
    ),
    "constant after a call": (
        "ROWS: Mapping[str, int] = {'a': 1}\n\n\ndef f(k: str) -> int:\n    if k in ROWS:\n        reset()\n        return ROWS[k]\n    return 0\n",
        "ROWS: Mapping[str, int] = {'a': 1}\n\n\ndef f(k: str) -> int:\n    if (value := ROWS.get(k)) is not None:\n        reset()\n        return value\n    return 0\n",
    ),
    "quoted key": (
        'def f(d: dict[str, int]) -> int:\n    if "a" in d:\n        return d["a"]\n    return 0\n',
        'def f(d: dict[str, int]) -> int:\n    if (value := d.get("a")) is not None:\n        return value\n    return 0\n',
    ),
    "assigned to an attribute": (
        "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        row.kept = d[k]\n    return 0\n",
        "def f(d: dict[str, int], k: str) -> object:\n    if (value := d.get(k)) is not None:\n        row.kept = value\n    return 0\n",
    ),
    "call after the read": (
        "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        return add(d[k], load())\n    return 0\n",
        "def f(d: dict[str, int], k: str) -> object:\n    if (value := d.get(k)) is not None:\n        return add(value, load())\n    return 0\n",
    ),
    "loop over a known list": (
        "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        for x in [1, 2]:\n            d[k] + x\n    return 0\n",
        "def f(d: dict[str, int], k: str) -> object:\n    if (value := d.get(k)) is not None:\n        for x in [1, 2]:\n            value + x\n    return 0\n",
    ),
    "loop over the entry": (
        "def f(d: dict[str, list[int]], k: str) -> object:\n    if k in d:\n        for x in d[k]:\n            use(x)\n    return 0\n",
        "def f(d: dict[str, list[int]], k: str) -> object:\n    if (value := d.get(k)) is not None:\n        for x in value:\n            use(x)\n    return 0\n",
    ),
    "read next to a keyword": (
        "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        return[1]if d[k]else[2]\n    return 0\n",
        "def f(d: dict[str, int], k: str) -> object:\n    if (value := d.get(k)) is not None:\n        return[1]if value else[2]\n    return 0\n",
    ),
}
_KEPT_LOOKUPS: Mapping[str, str] = {
    "call before the read": "def f(d: dict[str, int], k: str) -> int:\n    if k in d:\n        reset()\n        return d[k]\n    return 0\n",
    "await before the read": "async def f(d: dict[str, int], k: str) -> int:\n    if k in d:\n        return add(await load(), d[k])\n    return 0\n",
    "argument before the read": "def f(d: dict[str, int], k: str) -> int:\n    if k in d:\n        return add(load(), d[k])\n    return 0\n",
    "read in a loop with a call": "def f(d: dict[str, int], k: str) -> None:\n    if k in d:\n        for _ in range(3):\n            use(d[k])\n",
    "read under an entered context": "def f(d: dict[str, int], k: str) -> None:\n    if k in d:\n        with lock:\n            use(d[k])\n",
    "read when the generator runs": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        return (x + d[k] for x in range(3))\n    return None\n",
    "f-string that prints its text": "def f(d: dict[str, int], k: str) -> str:\n    if k in d:\n        return f'{d[k]=}'\n    return ''\n",
    "alias that allows None": "type Count = int | None\n\n\ndef f(d: dict[str, Count], k: str) -> Count:\n    if k in d:\n        return d[k]\n    return 0\n",
    "optional key": "def f(d: dict[str, int], k: str | None) -> int:\n    if k in d:\n        return d[k]\n    return 0\n",
    "module level": "D: dict[str, int] = {'a': 1}\nK: str = 'a'\nif K in D:\n    print(D[K])\n",
    "every name taken": "def f(d: dict[str, int], k: str, value, found, entry, item) -> int:\n    if k in d:\n        return d[k]\n    return 0\n",
    "qualified alias": "import typing\n\nCount = typing.Optional[int]\n\n\ndef f(d: dict[str, Count], k: str) -> object:\n    if k in d:\n        return d[k]\n    return 0\n",
    "literal that allows None": "from typing import Literal\n\n\ndef f(d: dict[str, Literal['x', None]], k: str) -> object:\n    if k in d:\n        return d[k]\n    return 0\n",
    "type variable": "from typing import TypeVar\n\nT = TypeVar('T')\n\n\ndef f(d: dict[str, T], k: str) -> object:\n    if k in d:\n        return d[k]\n    return 0\n",
    "Any by another name": "from typing import Any as A\n\n\ndef f(d: dict[str, A], k: str) -> object:\n    if k in d:\n        return d[k]\n    return 0\n",
    "local hides the module's annotation": "d: dict[str, int] = {}\n\n\ndef f(k: str) -> object:\n    d = other.load()\n    if k in d:\n        return d[k]\n    return 0\n",
    "class whose base builds something else": "class P:\n    def __new__(cls) -> Self | None: ...\n\n\nclass Q(P):\n    pass\n\n\ndef f(k: str) -> object:\n    d = {'a': Q()}\n    if k in d:\n        return d[k]\n    return 0\n",
    "attribute a subclass can replace": "class A:\n    def __init__(self) -> None:\n        self.t = {'a': 1}\n\n    def f(self, k: str) -> object:\n        if k in self.t:\n            return self.t[k]\n        return 0\n",
    "statement on the same line": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        x = d[k]; print('side')\n        return x\n    return 0\n",
    "choice made by a call": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        return d[k] if change(d) else 0\n    return 0\n",
    "comprehension with a call": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        return [(d[k], change(d)) for _ in range(2)]\n    return 0\n",
    "target read after the value": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        out[d[k]] = change(d)\n    return 0\n",
    "keyword read after unpacked arguments": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        return add(x=d[k], *change(d))\n    return 0\n",
    "index that moves": "def f(d: dict[str, int], names: list[str], i: int) -> object:\n    if names[i] in d:\n        i += 1\n        return d[names[i]]\n    return 0\n",
    "key captured by a match": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        match other:\n            case str() as k:\n                return d[k]\n    return 0\n",
    "changed through another name": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        e |= {k: 9}\n        return d[k]\n    return 0\n",
    "loop over a generator": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        for _ in rows:\n            return d[k]\n    return 0\n",
    "list of a generator": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        list(rows)\n        return d[k]\n    return 0\n",
    "mutable constant after a call": "ROWS = {'a': 1}\n\n\ndef f(k: str) -> int:\n    if k in ROWS:\n        reset()\n        return ROWS[k]\n    return 0\n",
    "assigned name read later": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        x = d[k]\n        later.append(lambda: x)\n    return 0\n",
    "class body": "def f(d: dict[str, int], k: str) -> object:\n    class C(Base):\n        if k in d:\n            x = d[k]\n            y = 1\n\n    return C\n",
    "template string": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        return t'{d[k]}'\n    return 0\n",
    "nested f-string that prints its text": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        return f'{str(f\"{d[k]}\")=}'\n    return 0\n",
    "local names listed": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        print(d[k])\n        return sorted(locals())\n    return 0\n",
    "entry narrowed before": "def f(d: dict[str, int | str]) -> object:\n    d['a'] = 1\n    if 'a' in d:\n        return d['a']\n    return 0\n",
    "live view after a call": "from types import MappingProxyType\n\n_rows = {'a': 1}\nROWS = MappingProxyType(_rows)\n\n\ndef f(k: str) -> int:\n    if k in ROWS:\n        reset()\n        return ROWS[k]\n    return 0\n",
    "append to an audit log": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        log.append(k)\n        return d[k]\n    return 0\n",
    "bare decorator": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        @register\n        def h() -> None: ...\n        \n        return d[k]\n    return 0\n",
    "class creation": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        class P(Base): ...\n        \n        return d[k]\n    return 0\n",
    "import in the branch": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        import plugin\n        \n        return d[k]\n    return 0\n",
    "generator unpacked": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        first, *rest = rows\n        return d[k]\n    return 0\n",
    "generator in a list": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        use = [*rows]\n        return d[k]\n    return 0\n",
    "search in a generator": "def f(d: dict[str, int], k: str) -> object:\n    if k in d:\n        found = 5 in rows\n        return d[k]\n    return 0\n",
    "protocol that None fits": "from typing import Protocol\n\n\nclass V(Protocol):\n    def __str__(self) -> str: ...\n\n\ndef f(d: dict[str, V], k: str) -> object:\n    if k in d:\n        return d[k]\n    return 0\n",
    "attribute the base can replace": "from typing import final\n\n\n@final\nclass A(Base):\n    def __init__(self) -> None:\n        self.t = {'a': 1}\n\n    def f(self, k: str) -> object:\n        if k in self.t:\n            return self.t[k]\n        return 0\n",
    "type tested twice": "def f(d: dict[str, int | str], k: str) -> str:\n    if k in d:\n        if isinstance(d[k], int):\n            return 'n'\n        elif isinstance(d[k], str):\n            return 's'\n    return ''\n",
    "conditional constructor": "class P:\n    if NEW:\n\n        def __new__(cls) -> P | None: ...\n\n\ndef f(k: str) -> object:\n    d = {'a': P()}\n    if k in d:\n        return d[k]\n    return 0\n",
}


def test_binds_a_lookup_whose_types_are_known(subtests: pytest.Subtests) -> None:
    for case, (source, expected) in _FIXED_LOOKUPS.items():
        with subtests.test(case=case):
            fixed = fix_source(Path("app/read.py"), _HEAD + source, rule_ids=[_LOOKUP])
            assert fixed == _HEAD + expected
            assert fix_source(Path("app/read.py"), fixed, rule_ids=[_LOOKUP]) == fixed


def test_keeps_a_lookup_that_get_could_change(subtests: pytest.Subtests) -> None:
    for case, source in _KEPT_LOOKUPS.items():
        with subtests.test(case=case):
            assert fix_source(Path("app/read.py"), _HEAD + source, rule_ids=[_LOOKUP]) == _HEAD + source


@pytest.mark.parametrize(("end", "fixable"), [(20, False), (19, True)])
def test_keeps_the_columns_of_an_accepted_type_error(tmp_path: Path, end: int, *, fixable: bool) -> None:
    source = "def f(d: dict[str, int], k: str) -> int:\n    if k in d:\n        x = [d[k]]\n        return x[0]\n    return 0\n"
    path = tmp_path / "read.py"
    path.write_text(source, encoding="utf-8")
    (tmp_path / ".git").mkdir()
    error = {"code": "reportAny", "range": {"startColumn": 12, "endColumn": end - 2, "lineCount": 1}}
    (tmp_path / ".basedpyright").mkdir()
    (tmp_path / ".basedpyright/baseline.json").write_text(json.dumps({"files": {"./read.py": [error]}}))
    assert (fix_source(path, source, rule_ids=[_LOOKUP]) != source) is fixable
    (tmp_path / ".basedpyright/baseline.json").write_text('"./read.py" <<<<<<<')
    assert fix_source(path, source, rule_ids=[_LOOKUP]) != source


def _checkout(root: Path, files: Mapping[str, str]) -> None:
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)


_LANGUAGE = "class Language(str):\n    pass\n"
_TEXTS = (
    "from acme.app.catalog import AR, EN\n{imported}\nTEXTS: Final = {{AR: 'Nothing was sent.', EN: 'All was sent.'}}\n"
)
_TYPING = "from collections.abc import Mapping\nfrom typing import TYPE_CHECKING, Final\n\n"


def _texts(imported: str) -> str:
    return _TYPING + _TEXTS.format(imported=imported)


def test_names_the_class_of_an_imported_constant(tmp_path: Path, subtests: pytest.Subtests) -> None:
    catalog = "from acme.shared.language import Language\n\nAR = Language('ar')\nEN = Language('en')\n"
    _checkout(
        tmp_path,
        {
            "libs/shared/acme/shared/language.py": _LANGUAGE,
            "apps/app/acme/app/catalog.py": catalog,
            "apps/app/pyproject.toml": '[project]\nname = "app"\nrequires-python = ">=3.14"\n',
        },
    )
    path = tmp_path / "apps/app/acme/app/texts.py"
    runtime = "from acme.shared.language import Language\n"
    typed = "\nif TYPE_CHECKING:\n    from acme.shared.language import Language\n"
    other = "from acme.other import Language\n"
    for case, imported, fixable in (
        ("runtime import", runtime, True),
        ("type checking import", typed, True),
        ("class not imported", "", False),
        ("another class of that name", other, False),
    ):
        with subtests.test(case=case):
            source = _texts(imported)
            expected = source.replace("TEXTS: Final =", "TEXTS: Final[Mapping[Language, str]] =")
            path.write_text(source, encoding="utf-8")
            assert fix_source(path, source, rule_ids=[_CONSTANT]) == (expected if fixable else source)


def test_names_no_class_that_a_call_may_not_build(tmp_path: Path, subtests: pytest.Subtests) -> None:
    project = '[project]\nname = "app"\nrequires-python = ">=3.14"\n'
    path = tmp_path / "app/rows.py"
    builds = "class P:\n    pass\n"
    for case, declared, fixable in (
        ("plain", builds, True),
        ("base builds a number", "class B:\n    def __new__(cls) -> int: ...\n\n\nclass P(B):\n    pass\n", False),
        ("own decorator called unique", f"def unique(cls): ...\n\n\n@unique\n{builds}", False),
        ("decorator from the library", f"from dataclasses import dataclass\n\n\n@dataclass\n{builds}", True),
        ("unknown base", "from other import B\n\n\nclass P(B):\n    pass\n", False),
    ):
        with subtests.test(case=case):
            source = f"{_TYPING}{declared}\n\nROWS: Final = {{'first': P()}}\n"
            expected = source.replace("ROWS: Final =", "ROWS: Final[Mapping[str, P]] =")
            _checkout(tmp_path, {"pyproject.toml": project, "app/rows.py": source})
            assert fix_source(path, source, rule_ids=[_CONSTANT]) == (expected if fixable else source)


def test_two_files_of_one_module_name_prove_nothing(tmp_path: Path) -> None:
    lookup = "from acme.shared.rows import ROWS\n\n\ndef f(k: str) -> int:\n    if k in ROWS:\n        return ROWS[k]\n    return 0\n"
    rows = "libs/{}/acme/shared/rows.py"
    path = tmp_path / "apps/app/acme/app/read.py"
    _checkout(tmp_path, {rows.format("one"): "ROWS = {'a': 1}\n", str(path.relative_to(tmp_path)): lookup})
    assert fix_source(path, lookup, rule_ids=[_LOOKUP]) != lookup
    _checkout(tmp_path, {rows.format("two"): "ROWS = {'a': None}\n"})
    assert fix_source(path, lookup, rule_ids=[_LOOKUP]) == lookup
