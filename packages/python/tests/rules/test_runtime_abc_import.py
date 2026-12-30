from pathlib import Path

import pytest

from sarj_python_lint.autofix import fix_source


_RULE = "prefer-read-only-container-parameter"
_PROJECT = '[project]\nname = "app"\nversion = "1"\nrequires-python = ">=3.14"\n'
_COUNT = "def count(items: list[str]) -> int:\n    return len(items)\n"
_COUNTED = "def count(items: Sequence[str]) -> int:\n    return len(items)\n"
_LOOKUP = "\n\ndef lookup(key: str, labels: dict[str, str]) -> str | None:\n    return labels.get(key)\n"
_LOOKED_UP = "\n\ndef lookup(key: str, labels: Mapping[str, str]) -> str | None:\n    return labels.get(key)\n"
_GUARD = "if TYPE_CHECKING:\n    from collections.abc import Sequence\n"
_TYPING = "from typing import TYPE_CHECKING\n"


def _fix(root: Path, source: str) -> str:
    (root / "pyproject.toml").write_text(_PROJECT, encoding="utf-8")
    fixed = fix_source(root / "tools.py", source, rule_ids=[_RULE])
    assert fix_source(root / "tools.py", fixed, rule_ids=[_RULE]) == fixed
    return fixed


def test_moves_the_import_and_drops_what_becomes_empty(tmp_path: Path, subtests: pytest.Subtests) -> None:
    cases = {
        "only_import": (f"{_TYPING}\n\n{_GUARD}\n\n", "from collections.abc import Sequence\n\n\n"),
        "one_blank_line_above": (f"{_TYPING}\n{_GUARD}\n\n", "from collections.abc import Sequence\n\n\n"),
        "one_line_guard": (
            f"{_TYPING}\n\nif TYPE_CHECKING: from collections.abc import Sequence\n\n\n",
            "from collections.abc import Sequence\n\n\n",
        ),
        "docstring_above": (
            f'"""Tools."""\n\n{_TYPING}\nimport models\n\n\n{_GUARD}\n\n',
            '"""Tools."""\n\nfrom collections.abc import Sequence\n\nimport models\n\n\n',
        ),
        "other_typing_names": (
            f"import re\nfrom typing import TYPE_CHECKING, Final\n\n\n{_GUARD}\n\nX: Final = re.compile('x')\n\n\n",
            "from collections.abc import Sequence\nimport re\nfrom typing import Final\n\n\nX: Final = re.compile('x')\n\n\n",
        ),
        "typing_names_on_rows": (
            f"from typing import (\n    TYPE_CHECKING,\n    Final,\n)\n\n\n{_GUARD}\n\nX: Final = 1\n\n\n",
            "from collections.abc import Sequence\nfrom typing import (\n    Final,\n)\n\n\nX: Final = 1\n\n\n",
        ),
        "guard_used_again": (
            f"{_TYPING}\n\n{_GUARD}\n\nif TYPE_CHECKING:\n    X = 1\n\n\n",
            f"from collections.abc import Sequence\n{_TYPING}\n\nif TYPE_CHECKING:\n    X = 1\n\n\n",
        ),
        "existing_runtime_import": (
            f"from collections.abc import Mapping\n{_TYPING}\n\n{_GUARD}\n\nX: Mapping[str, int] = {{}}\n\n\n",
            "from collections.abc import Mapping, Sequence\n\n\nX: Mapping[str, int] = {}\n\n\n",
        ),
        "qualified_guard": (
            "import typing\n\n\nif typing.TYPE_CHECKING:\n    from collections.abc import Sequence\n\n\nX: typing.Final = 1\n\n\n",
            "from collections.abc import Sequence\nimport typing\n\n\nX: typing.Final = 1\n\n\n",
        ),
    }
    for case, (before, after) in cases.items():
        with subtests.test(case):
            assert _fix(tmp_path, before + _COUNT) == after + _COUNTED
            windows = (before + _COUNT).replace("\n", "\r\n")
            assert _fix(tmp_path, windows) == (after + _COUNTED).replace("\n", "\r\n")


def test_keeps_the_rest_of_the_type_checking_block(tmp_path: Path, subtests: pytest.Subtests) -> None:
    abc_import = "    from collections.abc import Sequence\n"
    cases = {
        "same_statement": (
            "    from collections.abc import Callable, Sequence\n",
            "    from collections.abc import Callable\n",
        ),
        "alias_beside_it": (
            "    from collections.abc import Sequence, Set as AbstractSet\n",
            "    from collections.abc import Set as AbstractSet\n",
        ),
        "row_of_its_own": (
            "    from collections.abc import (\n        Callable,\n        Sequence,\n    )\n",
            "    from collections.abc import (\n        Callable,\n    )\n",
        ),
        "own_group_first": (f"{abc_import}\n    from models import Job\n", "    from models import Job\n"),
        "own_group_last": (f"    from models import Job\n\n{abc_import}", "    from models import Job\n"),
        "shared_group": (
            f"{abc_import}    from pathlib import Path\n\n    from models import Job\n",
            "    from pathlib import Path\n\n    from models import Job\n",
        ),
        "comment_on_a_neighbour": (
            f"{abc_import}\n    # Jobs import tools.\n    from models import Job\n",
            None,
        ),
    }
    for case, (before, after) in cases.items():
        with subtests.test(case):
            source = f"{_TYPING}\n\nif TYPE_CHECKING:\n{before}\n\n{_COUNT}"
            expected = (
                source
                if after is None
                else (f"from collections.abc import Sequence\n{_TYPING}\n\nif TYPE_CHECKING:\n{after}\n\n{_COUNTED}")
            )
            assert _fix(tmp_path, source) == expected


def test_moves_every_needed_name_at_once(tmp_path: Path, subtests: pytest.Subtests) -> None:
    after = f"from collections.abc import Mapping, Sequence\n\n\n{_COUNTED}{_LOOKED_UP}"
    guards = {
        "one_statement": "    from collections.abc import Mapping, Sequence\n",
        "one_is_missing": "    from collections.abc import Sequence\n",
    }
    for case, guard in guards.items():
        with subtests.test(case):
            assert _fix(tmp_path, f"{_TYPING}\n\nif TYPE_CHECKING:\n{guard}\n\n{_COUNT}{_LOOKUP}") == after


def test_annotation_that_a_framework_may_read_keeps_the_import(tmp_path: Path, subtests: pytest.Subtests) -> None:
    head = f"from dataclasses import dataclass\n{_TYPING}\n\n{_GUARD}\n\n{_COUNT}\n\n"
    optional = "names: Sequence[str] | None = None"
    cases = {
        "public_function": f"def load({optional}) -> int:\n    return len(names or ())\n",
        "public_function_keyword": f"def load(*, {optional}) -> int:\n    return len(names or ())\n",
        "metadata": "def load(names: Annotated[Sequence[str], Query()]) -> int:\n    return len(names)\n",
        "required_parameter": "def load(names: Sequence[str] | str) -> int:\n    return len(names)\n",
        "result": "@app.get('/')\ndef load() -> Sequence[str]:\n    return ()\n",
        "required_field": "@dataclass\nclass Page:\n    names: Sequence[str] | str\n",
        "quoted": "def load(names: 'Sequence[str] | None' = None) -> int:\n    return len(names or ())\n",
        "quoted_alias": "Names = 'Sequence[str] | None'\n",
        "type_alias": "type Names = Sequence[str] | None\n",
        "field": f"@dataclass\nclass Page:\n    {optional}\n",
        "constructor": f"class Page:\n    def __init__(self, {optional}) -> None:\n        self.names = names\n",
        "private_function_handed_on": f"def _load({optional}) -> int:\n    return len(names or ())\n\n\nTOOLS = [_load]\n",
        "private_method_handed_on": f"class Page:\n    @staticmethod\n    def _load({optional}) -> int:\n        return len(names or ())\n\n\nTOOLS = [Page._load]\n",
    }
    for case, body in cases.items():
        with subtests.test(case):
            assert _fix(tmp_path, head + body) == head + body


def test_annotation_that_no_framework_can_have_read_moves_the_import(tmp_path: Path, subtests: pytest.Subtests) -> None:
    head = f"from typing import TYPE_CHECKING, ClassVar\n\n\n{_GUARD}\n\n{_COUNT}\n\n"
    cases = {
        "private_function": "def _load(names: Sequence[str] | None = None) -> int:\n    return len(names or ())\n\n\nSIZE = _load()\n",
        "private_result": "def _load() -> Sequence[str]:\n    return ()\n\n\nSIZE = len(_load())\n",
        "class_constant": "class Page:\n    names: ClassVar[Sequence[str]] = ()\n",
        "local_variable": "def load() -> None:\n    names: Sequence[str] = ()\n",
        "module_constant": "NAMES: Sequence[str] = ()\n",
        "docstring": 'def load() -> None:\n    """Read a Sequence."""\n',
    }
    for case, body in cases.items():
        with subtests.test(case):
            assert "\n    from collections" not in _fix(tmp_path, head + body)


def test_leaves_the_import_when_the_move_is_unclear(tmp_path: Path, subtests: pytest.Subtests) -> None:
    router = "from fastapi import APIRouter\n\nrouter = APIRouter()\n"
    endpoint = (
        "\n\n@router.get('/')\ndef read(names: Sequence[str] | None = None) -> int:\n    return len(names or ())\n"
    )
    cases = {
        "comment_on_the_import": f"{_TYPING}\n\nif TYPE_CHECKING:\n    from collections.abc import Sequence  # typing only\n\n\n{_COUNT}",
        "comment_above_the_import": f"{_TYPING}\n\nif TYPE_CHECKING:\n    # typing only\n    from collections.abc import Sequence\n\n\n{_COUNT}",
        "comment_below_the_import": f"{_TYPING}\n\n{_GUARD}    # typing only\n\n\n{_COUNT}",
        "comment_above_the_guard": f"{_TYPING}\n\n# typing only\n{_GUARD}\n\n{_COUNT}",
        "comment_on_the_guard": f"{_TYPING}\n\nif TYPE_CHECKING:  # typing only\n    from collections.abc import Sequence\n\n\n{_COUNT}",
        "else_branch": f"{_TYPING}\n\n{_GUARD}else:\n    Sequence = object\n\n\n{_COUNT}",
        "else_branch_for_another_name": f"{_TYPING}\n\n{_GUARD}else:\n    X = 1\n\n\n{_COUNT}",
        "renamed_guard": f"from typing import TYPE_CHECKING as CHECKING\n\n\nif CHECKING:\n    from collections.abc import Sequence\n\n\n{_COUNT}",
        "typing_import_unused_afterwards": f"import typing\n\n\nif typing.TYPE_CHECKING:\n    from collections.abc import Sequence\n\n\n{_COUNT}",
        "typing_source": f"{_TYPING}\n\nif TYPE_CHECKING:\n    from typing import Sequence\n\n\n{_COUNT}",
        "two_blocks_become_empty": f"{_TYPING}\n\n{_GUARD}\nif TYPE_CHECKING:\n    from collections.abc import Mapping\n\n\n{_COUNT}{_LOOKUP}",
        "imports_follow_the_guard": f"{_TYPING}\n\n{_GUARD}\nimport re\n\n\n{_COUNT}",
        "guard_ends_the_file": f"{_TYPING}\n\n{_COUNT}\n\n{_GUARD}",
        "guard_ends_the_file_without_a_newline": f"{_TYPING}\n\n{_COUNT}\n\n{_GUARD.rstrip()}",
        "runtime_alias": f"from collections.abc import Sequence as Seq\n{_TYPING}\n\n{_GUARD}\n\nX: Seq[int] = ()\n\n\n{_COUNT}",
        "collection_that_fastapi_rejects": f"{_TYPING}\n\nif TYPE_CHECKING:\n    from collections.abc import Collection\n\n\ndef count(items: set[str]) -> int:\n    return len(items)\n",
        "semicolon": f"{_TYPING}\n\nif TYPE_CHECKING:\n    from collections.abc import Sequence; import re\n\n\n{_COUNT}",
        "backslash": f"{_TYPING}\n\nif TYPE_CHECKING:\n    from collections.abc import \\\n        Sequence\n\n\n{_COUNT}",
        "guard_below_the_function": f"{_TYPING}\nfrom app import x\n\n\n{_COUNT}\n\n{_GUARD}from collections.abc import Mapping\n",
        "framework_reads_another_signature": f"{router}{_TYPING}\n\n{_GUARD}\n\n{_COUNT}{endpoint}",
        "signature_handed_on": f"{_TYPING}\n\n{_GUARD}\n\n{_COUNT}\n\ndef total(names: Sequence[str] = ()) -> int:\n    return len(names)\n\n\nTOOLS = [total]\n",
    }
    for case, source in cases.items():
        with subtests.test(case):
            assert _fix(tmp_path, source) == source
