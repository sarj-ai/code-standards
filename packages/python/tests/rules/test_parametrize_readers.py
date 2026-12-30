from collections.abc import Mapping
from pathlib import Path
import subprocess
import sys
from typing import Final

import pytest

from sarj_python_lint.autofix import fix_source


_RULE: Final = "prefer-single-parametrize-contract"
_STACK: Final = "@pytest.mark.parametrize('mode', ['a', 'b'])\n@pytest.mark.parametrize('kind', [1, 2])\n"
_ONE: Final = "@pytest.mark.parametrize(('kind', 'mode'), [(kind, mode) for kind in [1, 2] for mode in ['a', 'b']])\n"
_TEST: Final = "def test_value(kind, mode):\n    assert kind and mode\n"
_SOURCE: Final = f"import pytest\n{_STACK}{_TEST}"
_TELLS_STACKS_APART: Final[Mapping[str, str]] = {
    "counts": "def check(item):\n    return sum(1 for _ in item.iter_markers('parametrize')) > 1\n",
    "keyword": "def check(item):\n    return list(item.iter_markers(name='parametrize'))\n",
    "every_mark": "def check(item):\n    return list(item.iter_markers())\n",
    "computed_name": "def check(item, name):\n    return item.get_closest_marker(name)\n",
    "expanded_name": "def check(item, names):\n    return item.get_closest_marker(*names)\n",
    "closest": "def check(item):\n    return item.get_closest_marker('parametrize').args\n",
    "with_node": "def check(item):\n    return list(item.iter_markers_with_node('parametrize'))\n",
    "stored_method": "def check(item):\n    read = item.iter_markers\n    return read('parametrize')\n",
    "own": "def check(item):\n    return len(item.own_markers)\n",
    "unpacked": "from _pytest.mark.structures import get_unpacked_marks as marks\n",
    "pattern": "def check(item):\n    match item:\n        case object(own_markers=[_, _]):\n            return True\n",
    "id_hook": "def pytest_make_parametrize_id(config, val, argname):\n    return 'x'\n",
    "joined_ids": "def check(item):\n    return item.callspec._idlist\n",
    "assigned_id_hook": "def name(config, val, argname):\n    return argname\n\n\npytest_make_parametrize_id = name\n",
    "imported_id_hook": "from naming import pytest_make_parametrize_id\n",
    "broken": "def check(item):\n    return item.own_markers[\n",
}
_READS_OTHER_MARKS: Final[Mapping[str, str]] = {
    "another_mark": "def check(item):\n    return item.get_closest_marker('slow') or list(item.iter_markers(name='slow'))\n",
    "declares_marks": "import pytest\n\npytestmark = pytest.mark.slow\n",
    "text": "NAMES = ('own_markers', 'iter_markers')\n",
}


_CANNOT_SEE_THE_STACK: Final[Mapping[str, str]] = {
    "fixture": "@pytest.fixture\ndef store(request):\n    return request.param\n",
    "subprocess": "import subprocess\nsubprocess.run(['ls'], check=True)\n",
    "repository_root": "from pathlib import Path\nTEXT = (Path(__file__).resolve().parents[3] / 'a.toml').read_text()\n",
    "sibling_file": "from pathlib import Path\nTEXT = Path(__file__).with_name('case.json').read_text()\n",
    "directory": "import os\nHERE = os.path.dirname(__file__)\n",
}


_READS_OWN_MARKS: Final[Mapping[str, str]] = {
    "function": "def check(request):\n    return request.function.pytestmark\n",
    "keyword_item": "def check(item):\n    return item.keywords['parametrize'].args\n",
    "keyword_get": "def check(item):\n    return item.keywords.get('parametrize')\n",
    "by_name": "def check(function):\n    return getattr(function, 'pytestmark', [])\n",
}


def _checkout(root: Path, other: str, name: str = "support/plugin.py") -> Path:
    subprocess.run(["git", "init", "-q", str(root)], check=True, timeout=30)
    path = root / "tests" / "test_value.py"
    path.parent.mkdir()
    path.write_text(_SOURCE)
    (root / name).parent.mkdir(exist_ok=True)
    (root / name).write_text(other)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, timeout=30)
    return path


@pytest.mark.parametrize("other", _TELLS_STACKS_APART.values(), ids=_TELLS_STACKS_APART.keys())
def test_a_file_that_tells_stacks_apart_withholds_the_fix(tmp_path: Path, other: str) -> None:
    path = _checkout(tmp_path, other)
    assert fix_source(path, _SOURCE, rule_ids=[_RULE]) == _SOURCE


@pytest.mark.parametrize("other", _READS_OTHER_MARKS.values(), ids=_READS_OTHER_MARKS.keys())
def test_a_file_that_reads_other_marks_keeps_the_fix(tmp_path: Path, other: str) -> None:
    path = _checkout(tmp_path, other)
    assert fix_source(path, _SOURCE, rule_ids=[_RULE]) == f"import pytest\n{_ONE}{_TEST}"


@pytest.mark.parametrize("other", _READS_OWN_MARKS.values(), ids=_READS_OWN_MARKS.keys())
def test_a_conftest_that_reads_pytestmark_withholds_the_fix(tmp_path: Path, other: str) -> None:
    path = _checkout(tmp_path, other, "tests/conftest.py")
    assert fix_source(path, _SOURCE, rule_ids=[_RULE]) == _SOURCE


@pytest.mark.parametrize(
    "around",
    [
        "@pytest.fixture(autouse=True)\ndef mark(request):\n    return request.keywords['parametrize'].args\n",
        "import traceback\nTEXT = traceback.format_exc()\n",
        "from pathlib import Path\nN = [p.read_text().count('@pytest.mark.') for p in Path(__file__).parent.glob('*.py')]\n",
    ],
    ids=["keywords", "traceback", "folder"],
)
def test_a_module_that_can_see_the_stack_withholds_the_fix(tmp_path: Path, around: str) -> None:
    (tmp_path / "pyproject.toml").touch()
    source = f"import pytest\n{around}{_STACK}{_TEST}"
    assert fix_source(tmp_path / "tests" / "test_value.py", source, rule_ids=[_RULE]) == source


def test_an_unstaged_edit_elsewhere_keeps_the_fix(tmp_path: Path) -> None:
    path = _checkout(tmp_path, _READS_OTHER_MARKS["declares_marks"], "tests/test_other.py")
    (tmp_path / "tests" / "test_other.py").write_text(_READS_OTHER_MARKS["declares_marks"] + "VALUE = 1\n")
    assert fix_source(path, _SOURCE, rule_ids=[_RULE]) != _SOURCE


def test_a_conftest_is_read_without_a_repository(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").touch()
    path = tmp_path / "tests" / "test_value.py"
    assert fix_source(path, _SOURCE, rule_ids=[_RULE]) != _SOURCE
    (tmp_path / "conftest.py").write_text(_TELLS_STACKS_APART["counts"])
    assert fix_source(path, _SOURCE, rule_ids=[_RULE]) == _SOURCE


def test_an_unfinished_edit_of_a_reader_withholds_the_fix(tmp_path: Path) -> None:
    path = _checkout(tmp_path, _READS_OTHER_MARKS["another_mark"])
    (tmp_path / "support" / "plugin.py").write_text(_TELLS_STACKS_APART["counts"])
    assert fix_source(path, _SOURCE, rule_ids=[_RULE]) == _SOURCE


@pytest.mark.parametrize("around", _CANNOT_SEE_THE_STACK.values(), ids=_CANNOT_SEE_THE_STACK.keys())
def test_code_that_cannot_see_the_stack_keeps_the_fix(tmp_path: Path, around: str) -> None:
    (tmp_path / "pyproject.toml").touch()
    source = f"import pytest\n{around}{_STACK}{_TEST.replace('mode)', 'mode, tmp_path, store)')}"
    fixed = fix_source(tmp_path / "tests" / "test_value.py", source, rule_ids=[_RULE])
    assert fixed == source.replace(_STACK, _ONE)


@pytest.mark.parametrize("name", ["id", "__kind"])
def test_names_a_comprehension_should_not_bind_withhold_the_fix(tmp_path: Path, name: str) -> None:
    (tmp_path / "pyproject.toml").touch()
    source = _SOURCE.replace("'kind'", repr(name)).replace("(kind,", f"({name},")
    assert fix_source(tmp_path / "tests" / "test_value.py", source, rule_ids=[_RULE]) == source


def test_values_that_pytest_escapes_keep_their_distinct_ids(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").touch()
    path = tmp_path / "tests" / "test_value.py"
    source = _SOURCE.replace("[1, 2]", r"['\t', '\\t', 'é', '\\xe9']")
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fixed != source
    path.parent.mkdir()
    collected: list[str] = []
    for text in (source, fixed):
        path.write_text(text)
        command = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-o", "addopts=", "tests"]
        result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=True, timeout=30)
        collected.append(result.stdout.partition("\n\n")[0])
    assert collected[0] == collected[1]
    assert collected[0].count("test_value[") == 8
