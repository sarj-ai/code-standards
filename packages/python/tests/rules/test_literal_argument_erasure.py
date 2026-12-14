from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.literal_argument_erasure import NoErasedLiteralArgument


_RECORDS = """\
from dataclasses import dataclass
from typing import Literal, NamedTuple

from pydantic import BaseModel

type BerthSide = Literal["port", "starboard"]
Tide = Literal["high", "low"]
type Single = Literal["only"]


@dataclass(frozen=True)
class BerthMarker:
    visit: str
    side: str


class Mooring(BaseModel):
    side: BerthSide
    tide: Tide | None = None
    label: str


class MooringView(BaseModel):
    side: str
    tide: str | None = None
    name: str = ""


class Slip(NamedTuple):
    visit: str
    side: str


class BerthBusy(Exception):
    def __init__(self, side: str) -> None:
        super().__init__(side)
        self.side = side


def assign(side: str) -> None: ...


def register(side_id: str) -> None: ...


def record(tide: str) -> None: ...
"""


def _check(body: str, path: str = "app/berths.py") -> list[str]:
    return [item.message for item in NoErasedLiteralArgument().check(Path(path), _RECORDS + body)]


def test_documented_examples() -> None:
    assert verify_native_rule(NoErasedLiteralArgument, analyze) == 2


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "def run(side: BerthSide) -> BerthMarker:\n    return BerthMarker('v', side)\n", id="dataclass-positional"
        ),
        pytest.param("def run(side: BerthSide) -> Slip:\n    return Slip('v', side=side)\n", id="named-tuple-keyword"),
        pytest.param("def run(m: Mooring) -> MooringView:\n    return MooringView(side=m.side)\n", id="model-field"),
        pytest.param(
            "def run(m: Mooring) -> MooringView:\n    return MooringView(side='port', tide=m.tide)\n",
            id="optional-into-optional",
        ),
        pytest.param("def run(side: BerthSide) -> None:\n    raise BerthBusy(side)\n", id="init-parameter"),
        pytest.param("def run(side: Literal['port', 'starboard']) -> None:\n    assign(side)\n", id="inline-literal"),
        pytest.param("def run(side: BerthSide | Tide) -> None:\n    assign(side)\n", id="union-of-aliases"),
        pytest.param("def run(m: Mooring) -> None:\n    current = m.side\n    assign(current)\n", id="local-of-field"),
        pytest.param(
            "class Dock:\n"
            "    def run(self, side: BerthSide) -> None:\n"
            "        self._assign(side)\n\n"
            "    def _assign(self, side: str) -> None: ...\n",
            id="own-method",
        ),
    ],
)
def test_reports_literal_passed_to_bare_str_slot(body: str) -> None:
    [message] = _check(body)
    assert "annotate it" in message


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "def run(m: Mooring) -> MooringView:\n    return MooringView(side='port', name=m.side)\n",
            id="open-name-slot-only",
        ),
        pytest.param("def run(m: Mooring) -> None:\n    assign(m.label)\n", id="raw-source"),
        pytest.param(
            "def run(m: Mooring) -> None:\n    assign(m.side)\n    assign(m.label)\n", id="slot-also-receives-text"
        ),
        pytest.param(
            "def run(m: Mooring) -> None:\n    assign(m.side)\n    assign(f'{m.label}!')\n",
            id="slot-also-receives-fstring",
        ),
        pytest.param(
            "def run(m: Mooring) -> None:\n    if m.tide:\n        record(m.tide)\n", id="optional-into-required"
        ),
        pytest.param("def run(side: Single) -> None:\n    assign(side)\n", id="single-member"),
        pytest.param("def run(side: BerthSide) -> None:\n    assign(side.upper())\n", id="transformed"),
        pytest.param(
            "def keep(side: BerthSide) -> None: ...\n\n\ndef run(m: Mooring) -> None:\n    keep(m.side)\n",
            id="already-literal-slot",
        ),
        pytest.param("def run(m: Mooring) -> None:\n    assign('port')\n", id="constant-left-to-627"),
        pytest.param("def run(side: BerthSide) -> None:\n    register(side)\n", id="identifier-slot"),
    ],
)
def test_ignores_typed_open_or_shared_slots(body: str) -> None:
    assert _check(body) == []


def test_ignores_test_modules() -> None:
    assert _check("def run(side: BerthSide) -> None:\n    assign(side)\n", "tests/test_berths.py") == []


def test_finding_names_the_slot_and_literal_as_a_warning() -> None:
    [finding] = NoErasedLiteralArgument().check(
        Path("app/berths.py"), _RECORDS + "def run(side: BerthSide) -> None:\n    assign(side)\n"
    )
    assert finding.severity is Severity.WARNING
    assert "`assign` parameter `side` is `str`" in finding.message
    assert "`BerthSide`" in finding.message


def _analyze(tmp_path: Path, files: dict[str, str]) -> list[tuple[str, int]]:
    paths: list[Path] = []
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        paths.append(path)
    return [(item.path.name, item.line) for item in analyze([NoErasedLiteralArgument.id], paths)]


def test_cross_module_receiver_keeps_shared_slots_for_private_domains(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/marks.py": (
            "from dataclasses import dataclass\n\n\n"
            "@dataclass(frozen=True)\n"
            "class Mark:\n"
            "    visit: str\n"
            "    side: str\n\n\n"
            "class Finding:\n"
            "    def __init__(self, source: str) -> None:\n"
            "        self.source = source\n"
        ),
        "app/dock.py": (
            "from typing import Literal\n\n"
            "from app.marks import Finding, Mark\n\n"
            'type BerthSide = Literal["port", "starboard"]\n'
            'type _Tool = Literal["sonar", "radar"]\n\n\n'
            "def mark(visit: str, side: BerthSide) -> Mark:\n"
            "    return Mark(visit, side)\n\n\n"
            "def report(tool: _Tool) -> Finding:\n"
            "    return Finding(tool)\n"
        ),
    }
    assert _analyze(tmp_path, files) == [("dock.py", 10)]
