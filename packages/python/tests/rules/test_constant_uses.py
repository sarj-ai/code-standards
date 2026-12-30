from collections.abc import Mapping
from pathlib import Path
import subprocess

import pytest

from sarj_python_lint.autofix import fix_source


_RULE = "prefer-read-only-mapping-constant"
_IMMUTABLE_RULE = "prefer-immutable-module-constant"
_HEADER = "from collections.abc import Mapping\nfrom typing import Final\n\n"
_DECLARED = "LABELS: Final[dict[str, str]] = {'a': 'b'}\n"
_PRIVATE = _DECLARED.replace("LABELS", "_LABELS")
_READ_ELSEWHERE: Mapping[str, str] = {
    "nothing": "",
    "subscript": "from app.table import LABELS\n\n\ndef label(key: str) -> str:\n    return LABELS[key]\n",
    "module": "from app import table\n\n\ndef label(key: str) -> str | None:\n    return table.LABELS.get(key)\n",
    "loop": "from app.table import LABELS\n\nNAMES = [name for name in LABELS]\n",
    "same_name": "from app.table import LABELS as LABELS\n",
    "exported": "from app.table import LABELS\n\n__all__ = ['LABELS']\n",
    "text": "MESSAGE = 'LABELS are fixed'\n",
    "views": "from app.table import LABELS\n\nfor key, text in LABELS.items():\n    print(key, text)\nNAMES = sorted(LABELS.keys())\nTEXT = ', '.join(LABELS.values())\n",
    "membership": "from app.table import LABELS\n\nKNOWN = 'a' in LABELS and 'b' in LABELS.values()\n",
    "choice": "from app.table import LABELS\n\nNAME = (LABELS if READY else {})['a']\n",
    "proxy": "from types import MappingProxyType\n\nfrom app.table import LABELS\n\nVIEW = MappingProxyType(LABELS)\n",
    "class_field": "class Other:\n    LABELS = ('x',)\n",
}
_WRITTEN_ELSEWHERE: Mapping[str, str] = {
    "item": "from app.table import LABELS\n\nLABELS['x'] = 'y'\n",
    "module_item": "from app import table\n\ntable.LABELS['x'] = 'y'\n",
    "deletion": "from app.table import LABELS\n\ndel LABELS['a']\n",
    "update": "from app.table import LABELS\n\nLABELS.update(x='y')\n",
    "rebound": "from app import table\n\ntable.LABELS = {}\n",
    "passed_on": "from app.table import LABELS\n\nregister(LABELS)\n",
    "union": "from app.table import LABELS\n\nMORE = LABELS | {'x': 'y'}\n",
    "copy": "from app.table import LABELS\n\nMORE = LABELS.copy()\n",
    "alias": "from app.table import LABELS as NAMES\n\nNAMES['x'] = 'y'\n",
    "typed": "from app.table import LABELS\n\nMORE: dict[str, str] = LABELS\n",
    "returned": "from app.table import LABELS\n\n\ndef labels() -> dict[str, str]:\n    return LABELS\n",
    "star": "from app.table import *\n\nLABELS['x'] = 'y'\n",
    "compared_view": "from app.table import LABELS\n\n\ndef same(names: set[str]) -> bool:\n    return LABELS.keys() == names\n",
    "stored_view": "from app.table import LABELS\n\nNAMES = LABELS.values()\n",
    "passed_view": "from app.table import LABELS\n\nregister(LABELS.keys())\n",
    "reversed_view": "from app.table import LABELS\n\nNAMES = list(reversed(LABELS.values()))\n",
    "local_name": "from app.table import LABELS\n\n\ndef names() -> bool:\n    table = LABELS\n    return table.keys() == {'a'}\n",
    "largest": "from app.table import LABELS\n\nmax(LABELS, OTHER, key=len)['x'] = 'y'\n",
    "own_filter": "from app.table import LABELS\nfrom tools import filter\n\nfilter(LABELS)\n",
    "renamed_filter": "from app.table import LABELS\nfrom tools import pick as filter\n\nfilter(LABELS)\n",
    "local_filter": "from app.table import LABELS\n\n\ndef filter(table: dict[str, str]) -> None: ...\n\n\nfilter(LABELS)\n",
    "property": "class Table(Protocol):\n    @property\n    def LABELS(self) -> dict[str, str]: ...\n",
    "protocol": "class Table(Protocol):\n    LABELS: dict[str, str]\n",
    "declared_first": "LABELS: dict[str, str]\nfrom app.table import LABELS\n",
    "fallback": "try:\n    from app.table import LABELS\nexcept ImportError:\n    LABELS = {}\n",
    "global": "def reset() -> None:\n    global LABELS\n    LABELS = {}\n",
    "broken": "from app.table import LABELS\n\nLABELS[\n",
}


def _checkout(root: Path, source: str, other: str) -> Path:
    (root / "app").mkdir()
    (root / "app/table.py").write_text(source, encoding="utf-8")
    (root / "other.py").write_text(other, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    return root / "app/table.py"


def _fix(path: Path, source: str, rule: str = _RULE) -> str:
    fixed = fix_source(path, source, rule_ids=[rule])
    assert fix_source(path, fixed, rule_ids=[rule]) == fixed
    return fixed


def test_public_constant_is_fixed_when_other_files_only_read_it(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for case, other in _READ_ELSEWHERE.items():
        with subtests.test(case):
            root = tmp_path / case
            root.mkdir()
            path = _checkout(root, _HEADER + _DECLARED, other)
            assert _fix(path, _HEADER + _DECLARED) == _HEADER + _DECLARED.replace("dict[", "Mapping[")


def test_public_constant_stays_when_another_file_needs_a_dict(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for case, other in _WRITTEN_ELSEWHERE.items():
        with subtests.test(case):
            root = tmp_path / case
            root.mkdir()
            path = _checkout(root, _HEADER + _DECLARED, other)
            assert _fix(path, _HEADER + _DECLARED) == _HEADER + _DECLARED


def test_public_constant_stays_without_a_repository_or_when_exported(tmp_path: Path) -> None:
    exported = f"{_HEADER}__all__ = ['LABELS']\n\n{_DECLARED}"
    assert _fix(tmp_path / "table.py", _HEADER + _DECLARED) == _HEADER + _DECLARED
    assert _fix(_checkout(tmp_path, exported, ""), exported) == exported


def test_private_constant_stays_when_another_file_writes_to_it(tmp_path: Path, subtests: pytest.Subtests) -> None:
    others = {
        "imported": ("from app.table import _LABELS\n\n_LABELS['x'] = 'y'\n", False),
        "comment_in_the_import": (
            "from app.table import (\n    # key = name\n    _LABELS,\n)\n\n_LABELS['x'] = 'y'\n",
            False,
        ),
        "exported_again": ("from app import _LABELS\n\n_LABELS['x'] = 'y'\n", False),
        "broken": ("from app.table import _LABELS\n\n_LABELS[\n", False),
        "module": ("from app import table\n\ntable._LABELS['x'] = 'y'\n", False),
        "read": ("from app.table import _LABELS\n\nNAME = _LABELS['a']\n", True),
        "namesake": ("_LABELS = {}\n_LABELS['x'] = 'y'\n", True),
        "namesake_beside_the_module": ("from app import table\n\n_LABELS = {}\n_LABELS['x'] = table.NAME\n", True),
    }
    for case, (other, is_fixed) in others.items():
        with subtests.test(case):
            root = tmp_path / case
            root.mkdir()
            path = _checkout(root, _HEADER + _PRIVATE, other)
            fixed = _HEADER + _PRIVATE.replace("dict[", "Mapping[")
            assert _fix(path, _HEADER + _PRIVATE) == (fixed if is_fixed else _HEADER + _PRIVATE)


def test_private_constant_of_a_package_stays_when_a_module_beside_it_writes_to_it(tmp_path: Path) -> None:
    source = _HEADER + _PRIVATE
    path = _checkout(tmp_path, source, "").rename(tmp_path / "app/__init__.py")
    (tmp_path / "app/writer.py").write_text("from . import _LABELS\n\n_LABELS['x'] = 'y'\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    assert _fix(path, source) == source


def test_class_constant_stays_when_a_subclass_elsewhere_declares_it(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for name in ("LABELS", "_LABELS"):
        with subtests.test(name):
            root = tmp_path / name
            root.mkdir()
            field = f"    {name}: ClassVar[dict[str, str]] = {{'a': 'b'}}\n"
            source = f"from collections.abc import Mapping\nfrom typing import ClassVar\n\n\nclass _Base:\n{field}"
            path = _checkout(
                root, source, f"from app.table import _Base\n\nLIMIT = 3\n\n\nclass Child(_Base):\n{field}"
            )
            assert _fix(path, source) == source


def test_constant_stays_when_a_notebook_or_too_many_files_name_it(tmp_path: Path) -> None:
    source = _HEADER + _DECLARED
    notebook = tmp_path / "notebook"
    crowd = tmp_path / "crowd"
    notebook.mkdir()
    crowd.mkdir()
    (notebook / "use.ipynb").write_text('{"cells": [{"source": ["LABELS"]}]}', encoding="utf-8")
    for number in range(81):
        (crowd / f"use_{number}.py").write_text(
            f"from app.table import LABELS\n\nX = LABELS['{number}']\n", encoding="utf-8"
        )
    assert _fix(_checkout(notebook, source, ""), source) == source
    assert _fix(_checkout(crowd, source, ""), source) == source


def test_undeclared_public_dictionary_follows_the_same_proof(tmp_path: Path, subtests: pytest.Subtests) -> None:
    source = "from collections.abc import Mapping\nfrom typing import Final\n\nLABELS = {'a': 'b'}\n"
    fixed = source.replace("LABELS =", "LABELS: Final[Mapping[str, str]] =")
    for cases, expected in ((_READ_ELSEWHERE, fixed), (_WRITTEN_ELSEWHERE, source)):
        for case, other in cases.items():
            with subtests.test(case):
                root = tmp_path / case
                root.mkdir()
                assert _fix(_checkout(root, source, other), source, _IMMUTABLE_RULE) == expected


def test_conditional_dictionary_beside_another_one_follows_the_same_proof(tmp_path: Path) -> None:
    header = "import sys\nfrom collections.abc import Mapping\nfrom typing import Final\n\n"
    source = f"{header}OTHER = {{'q': 'r'}}\nif sys.argv:\n    LABELS = {{'a': 'b'}}\n"
    writer = "from app.table import LABELS\n\nLABELS['x'] = 'y'\n"
    fixed = _fix(_checkout(tmp_path, source, writer), source, _IMMUTABLE_RULE)
    assert fixed == source.replace("OTHER =", "OTHER: Final[Mapping[str, str]] =")
