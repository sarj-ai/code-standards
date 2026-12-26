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
_CHECKER_IMPORT = "    from collections.abc import Sequence\n"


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


def _is_evaluable(fixed: str) -> bool:
    return (
        _FIXED in fixed and "\nfrom collections.abc import Sequence\n" in f"\n{fixed}" and _CHECKER_IMPORT not in fixed
    )


def test_public_function_gets_a_runtime_import(tmp_path: Path) -> None:
    assert _is_evaluable(_fix(tmp_path, _COUNT))


def test_type_checking_import_serves_annotations_that_cannot_be_evaluated(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    hands_on = "from tools import count\n\nDEPENDENCY = Depends(count)\n"
    bodies = {
        "other_parameter": "def count(items: list[str], job: Job) -> int:\n    return len(items)\n",
        "keyword_only": "def count(items: list[str], *, job: Job) -> int:\n    return len(items)\n",
        "same_parameter": "def count(items: list[Job]) -> int:\n    return len(items)\n",
        "union_in_a_container": "def count(items: list[str], jobs: dict[str, Job | None]) -> int:\n    return len(items)\n",
        "method": "class Runner(Base):\n    @staticmethod\n    def count(items: list[str], job: Job) -> int:\n        return len(items)\n",
    }
    for case, body in bodies.items():
        with subtests.test(case):
            (tmp_path / case).mkdir()
            fixed = _fix(tmp_path / case, body, other=hands_on)
            assert _FIXED in fixed
            assert _CHECKER_IMPORT in fixed


def test_annotations_that_may_be_evaluated_get_a_runtime_import(tmp_path: Path, subtests: pytest.Subtests) -> None:
    hands_on = "from tools import count\n\nDEPENDENCY = Depends(count)\n"
    bodies = {
        "optional": "def count(items: list[int], job: Job | None = None) -> int:\n    return len(items)\n",
        "optional_keyword": "def count(items: list[int], *, job: Job | None = None) -> int:\n    return len(items)\n",
        "same_optional": "def count(items: list[Job] | None = None) -> int:\n    return 0 if items is None else len(items)\n",
        "result_only": "def count(items: list[int]) -> Job:\n    return items[0]\n",
        "builtin_name": "def count(items: list[int], name: str) -> int:\n    return len(items)\n",
        "quoted": "def count(items: list[int], job: 'Job') -> int:\n    return len(items)\n",
        "metadata": "def count(items: list[int], job: Annotated[Job, Depends(load)]) -> int:\n    return len(items)\n",
        "named_metadata": "def count(items: list[int], job: Annotated[Job, JOB_DEP]) -> int:\n    return len(items)\n",
        "alias_of_metadata": "def count(items: list[int], job: Injected[Job]) -> int:\n    return len(items)\n",
        "built_default": "def count(items: list[int], job: Job = Depends(load)) -> int:\n    return len(items)\n",
        "bound_later": "def count(items: list[int], job: Job) -> int:\n    return len(items)\n\n\nJob = int\n",
        "type_parameter": "def count[Job](items: list[int], job: Job) -> int:\n    return len(items)\n",
    }
    for case, body in bodies.items():
        with subtests.test(case):
            (tmp_path / case).mkdir()
            assert _is_evaluable(_fix(tmp_path / case, body, other=hands_on))


def test_name_that_a_framework_imports_itself_does_not_stop_evaluation(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    for annotation, uses_checker_import in {
        "Sequence[str] | str": False,
        "Sequence": False,
        "Sequence[Any]": False,
        "Sequence[str]": True,
        "Sequence[Job] | str": True,
        "Literal['a', 'b']": False,
        "Union[Sequence[str], str]": False,
        "BaseModel | str": False,
        "Union[Job, str]": True,
    }.items():
        with subtests.test(annotation):
            body = f"def count(items: list[int], names: {annotation}) -> int:\n    return len(items) + len(names)\n"
            header = _HEADER.replace(
                "    from models",
                "    from typing import Literal, Union\n\n    from pydantic import BaseModel\n    from models",
            )
            fixed = _fix(tmp_path, body, header=header)
            assert (_FIXED in fixed and _CHECKER_IMPORT in fixed) is uses_checker_import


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


def test_function_handed_to_a_validator_gets_a_runtime_import(tmp_path: Path) -> None:
    body = "def _count(items: list[int]) -> int:\n    return len(items)\n\n\nRESULT = Annotated[list[int], AfterValidator(_count)]\n"
    assert _is_evaluable(_fix(tmp_path, body))


def test_own_function_named_like_a_plain_caller_is_not_trusted(tmp_path: Path) -> None:
    body = "def map(call: object, rows: object) -> object:\n    return call\n\n\ndef _count(items: list[int]) -> int:\n    return len(items)\n\n\nRESULT = map(_count, ROWS)\n"
    assert _FIXED not in _fix(tmp_path, body)
