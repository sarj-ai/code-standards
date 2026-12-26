from pathlib import Path
import subprocess

import pytest

from sarj_python_lint.autofix import fix_source


_RULE = "prefer-read-only-container-parameter"
_PROJECT = '[project]\nname = "app"\nversion = "1"\nrequires-python = ">=3.14"\n'
_HEADER = """\
from typing import TYPE_CHECKING, Annotated

from pydantic import AfterValidator

if TYPE_CHECKING:
    from collections.abc import Sequence
    from models import Job, str


"""
_COUNT = "def count(items: list[str]) -> int:\n    return len(items)\n"
_FIXED = "items: Sequence["


def _fix(root: Path, body: str, *, header: str = _HEADER, **files: str) -> str:
    source = header + body
    for name, text in {"pyproject.toml": _PROJECT, "tools.py": source}.items():
        (root / name).write_text(text, encoding="utf-8")
    for name, text in files.items():
        (root / f"{name}.py").write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    fixed = fix_source(root / "tools.py", source, rule_ids=[_RULE])
    assert fix_source(root / "tools.py", fixed, rule_ids=[_RULE]) == fixed
    return fixed


def test_type_checking_import_serves_a_function_that_every_file_only_calls(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    uses = {
        "nothing": "",
        "calls": "from tools import count\n\nTOTAL = count(['a'])\n",
        "module_call": "import tools\n\nTOTAL = tools.count(['a'])\n",
        "exported": "from tools import count\n\n__all__ = ['count']\n",
        "sentence": "MESSAGE = 'The count is wrong.'\n",
        "docstring": '"""count"""\n\nfrom tools import count\n',
    }
    for case, text in uses.items():
        with subtests.test(case):
            (tmp_path / case).mkdir()
            assert _FIXED in _fix(tmp_path / case, _COUNT, other=text)


def test_type_checking_import_does_not_serve_a_function_that_another_file_hands_on(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    uses = {
        "dependency": "from tools import count\n\nDEPENDENCY = Depends(count)\n",
        "module_dependency": "import tools\n\nDEPENDENCY = Depends(tools.count)\n",
        "renamed": "from tools import count as total\n\nDEPENDENCY = Depends(total)\n",
        "patched": "from unittest.mock import patch\n\nPATCH = patch('tools.count', autospec=True)\n",
        "stored": "import tools\n\ntools.count = print\n",
        "table": "from tools import count\n\nTOOLS = [count]\n",
        "namespace": "import tools\n\ntools.count([])\nTOOLS = vars(tools)\n",
        "computed": "import tools\n\ntools.count([])\nTOOL = getattr(tools, NAME)\n",
        "unreadable": "from tools import count\n\ndef broken(:\n",
    }
    for case, text in uses.items():
        with subtests.test(case):
            (tmp_path / case).mkdir()
            assert _FIXED not in _fix(tmp_path / case, _COUNT, other=text)


def test_type_checking_import_serves_annotations_that_cannot_be_evaluated(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    hands_on = "from tools import count\n\nDEPENDENCY = Depends(count)\n"
    bodies = {
        "other_parameter": "def count(items: list[str], job: Job) -> int:\n    return len(items)\n",
        "keyword_only": "def count(items: list[str], *, job: Job | None = None) -> int:\n    return len(items)\n",
        "same_parameter": "def count(items: list[Job]) -> int:\n    return len(items)\n",
        "method": "class Runner(Base):\n    @staticmethod\n    def count(items: list[str], job: Job) -> int:\n        return len(items)\n",
    }
    for case, body in bodies.items():
        with subtests.test(case):
            (tmp_path / case).mkdir()
            assert _FIXED in _fix(tmp_path / case, body, other=hands_on)


def test_annotations_that_may_be_evaluated_keep_the_type_checking_import_away(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    hands_on = "from tools import count\n\nDEPENDENCY = Depends(count)\n"
    bodies = {
        "result_only": "def count(items: list[int]) -> Job:\n    return items[0]\n",
        "builtin_name": "def count(items: list[int], name: str) -> int:\n    return len(items)\n",
        "quoted": "def count(items: list[int], job: 'Job') -> int:\n    return len(items)\n",
        "metadata": "def count(items: list[int], job: Annotated[Job, Depends(load)]) -> int:\n    return len(items)\n",
        "built_default": "def count(items: list[int], job: Job = Depends(load)) -> int:\n    return len(items)\n",
        "bound_later": "def count(items: list[int], job: Job) -> int:\n    return len(items)\n\n\nJob = int\n",
        "type_parameter": "def count[Job](items: list[int], job: Job) -> int:\n    return len(items)\n",
    }
    for case, body in bodies.items():
        with subtests.test(case):
            (tmp_path / case).mkdir()
            assert _FIXED not in _fix(tmp_path / case, body, other=hands_on)


def test_nested_function_that_is_only_called_uses_the_type_checking_import(tmp_path: Path) -> None:
    body = "def run() -> int:\n    def count(items: list[int]) -> int:\n        return len(items)\n\n    return count([1])\n"
    assert _FIXED in _fix(tmp_path, body)


def test_function_handed_to_a_caller_that_reads_no_annotations_is_fixed(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    calls = {
        "map": "list(map(_count, ROWS))",
        "filter": "list(filter(_count, ROWS))",
        "sorted": "sorted(ROWS, key=_count)",
        "max": "max(ROWS, key=_count)",
        "validator": "Annotated[list[int], AfterValidator(_count)]",
        "validator_by_name": "Annotated[list[int], AfterValidator(func=_count)]",
    }
    header = _HEADER.replace("\nif TYPE", "from collections.abc import Sequence\n\nif TYPE").replace(
        "    from collections.abc import Sequence\n", ""
    )
    body = "def _count(items: list[int]) -> int:\n    return len(items)\n\n\nRESULT = "
    for case, call in calls.items():
        with subtests.test(case):
            (tmp_path / case).mkdir()
            assert _FIXED in _fix(tmp_path / case, f"{body}{call}\n", header=header)


def test_validator_keeps_annotations_that_can_be_evaluated(tmp_path: Path) -> None:
    body = "def _count(items: list[int]) -> int:\n    return len(items)\n\n\nRESULT = Annotated[list[int], AfterValidator(_count)]\n"
    assert _FIXED not in _fix(tmp_path, body)


def test_own_function_named_like_a_plain_caller_is_not_trusted(tmp_path: Path) -> None:
    body = "def map(call: object, rows: object) -> object:\n    return call\n\n\ndef _count(items: list[int]) -> int:\n    return len(items)\n\n\nRESULT = map(_count, ROWS)\n"
    assert _FIXED not in _fix(tmp_path, body)
