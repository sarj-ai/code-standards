from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_copied_enum_members import NoCopiedEnumMembers


_DELIVERY = """\
from enum import StrEnum, unique


@unique
class LineReason(StrEnum):
    GREETING = "greeting"
    TOOL_LINE = "tool_line"
    FAILURE_LINE = "failure_line"
"""


def test_documented_examples() -> None:
    verify_native_rule(NoCopiedEnumMembers, analyze)


def _project(root: Path, copy: str, original: str = _DELIVERY) -> list[tuple[str, int]]:
    files = {
        "pyproject.toml": '[project]\nname = "example"\n',
        "app/__init__.py": '"""Application."""\n',
        "app/telemetry.py": original,
        "app/floor.py": copy,
    }
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return sorted(
        (item.path.relative_to(root).as_posix(), item.line) for item in analyze([NoCopiedEnumMembers.id], paths)
    )


_HEAD = "import enum\nfrom enum import StrEnum, unique\n\nfrom app.telemetry import LineReason\n\n\n"
_COPIED = '    GREETING = "greeting"\n    TOOL_LINE = "tool_line"\n    FAILURE_LINE = "failure_line"\n'


@pytest.mark.parametrize(
    "copy",
    [
        _HEAD + "@unique\nclass SpokenReason(StrEnum):\n" + _COPIED + '    FILLER = "filler"\n',
        _HEAD + "class SpokenReason(enum.StrEnum):\n" + _COPIED,
        _HEAD + 'class SpokenReason(StrEnum):\n    FILLER = "filler"\n' + _COPIED + "\n    @property\n"
        "    def audible(self) -> bool:\n        return True\n",
    ],
    ids=["superset", "equal-qualified-base", "reordered-with-method"],
)
def test_reports_an_enum_that_repeats_every_member_of_an_imported_enum(tmp_path: Path, copy: str) -> None:
    assert _project(tmp_path, copy)[0][0] == "app/floor.py"


@pytest.mark.parametrize(
    "copy",
    [
        _HEAD + "class SpokenReason(StrEnum):\n" + _COPIED.replace('"tool_line"', '"tool"'),
        _HEAD + "class SpokenReason(StrEnum):\n" + _COPIED.replace("TOOL_LINE", "TOOL"),
        _HEAD + "class SpokenReason(StrEnum):\n" + _COPIED.replace('    FAILURE_LINE = "failure_line"\n', ""),
        _HEAD + 'class SpokenReason(StrEnum):\n    FILLER = "filler"\n    BACKCHANNEL = "backchannel"\n\n\n'
        "type AnyReason = LineReason | SpokenReason\n",
        _HEAD + "class SpokenReason(StrEnum):\n" + _COPIED + "    FILLER = enum.auto()\n",
        _HEAD.replace("from app.telemetry import LineReason\n", "") + "class SpokenReason(StrEnum):\n" + _COPIED,
    ],
    ids=["value-differs", "name-differs", "subset", "composed-union", "computed-member", "no-import"],
)
def test_keeps_enums_that_do_not_copy_an_imported_enum(tmp_path: Path, copy: str) -> None:
    assert _project(tmp_path, copy) == []


def test_ignores_an_imported_enum_with_computed_members(tmp_path: Path) -> None:
    original = _DELIVERY.replace('"tool_line"', "enum.auto()").replace("from enum", "import enum\nfrom enum")
    copy = _HEAD + "class SpokenReason(StrEnum):\n" + _COPIED

    assert _project(tmp_path, copy, original) == []


def test_ignores_a_class_that_is_not_an_enum(tmp_path: Path) -> None:
    copy = _HEAD + "class SpokenReason:\n" + _COPIED

    assert _project(tmp_path, copy) == []


def test_reports_annotated_and_signed_numeric_enum_copies(tmp_path: Path) -> None:
    original = "from enum import IntEnum\n\nclass ExitCode(IntEnum):\n    OK: int = +0\n    TIMEOUT: int = -1\n"
    copy = (
        "from enum import IntEnum\n\nfrom app.telemetry import ExitCode as BaseExit\n\n\n"
        "class RunExit(IntEnum):\n    OK: int = 0\n    TIMEOUT: int = -1\n    CANCELLED = -2\n"
    )

    assert _project(tmp_path, copy, original) == [("app/floor.py", 6)]


def test_distinguishes_bool_from_int_enum_values(tmp_path: Path) -> None:
    original = "from enum import IntEnum\n\nclass Flag(IntEnum):\n    OFF = 0\n    ON = 1\n"
    copy = (
        "from enum import Enum\n\nfrom app.telemetry import Flag\n\n\n"
        "class BoolFlag(Enum):\n    OFF = False\n    ON = True\n"
    )

    assert _project(tmp_path, copy, original) == []


def test_ignores_annotated_computed_enum_members(tmp_path: Path) -> None:
    copy = _HEAD + "class SpokenReason(StrEnum):\n" + _COPIED + "    FILLER: str = enum.auto()\n"

    assert _project(tmp_path, copy) == []
