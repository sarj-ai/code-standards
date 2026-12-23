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


@pytest.mark.parametrize(
    ("argument", "expected"),
    [
        pytest.param("choose()", ["Phase"], id="call"),
        pytest.param("await load()", ["Phase"], id="awaited-call"),
        pytest.param("load()", [], id="coroutine"),
        pytest.param("fallback()", [], id="open-call"),
        pytest.param("chosen", ["Phase"], id="local-of-call"),
        pytest.param("phase if flag else None", ["Phase"], id="conditional-none"),
        pytest.param("'draft' if flag else phase", ["Phase"], id="conditional-member"),
        pytest.param("'archive' if flag else phase", [], id="conditional-needs-wider-literal"),
        pytest.param("phase if flag else fallback()", [], id="conditional-open-branch"),
        pytest.param("'draft' if flag else 'final'", [], id="conditional-constants"),
        pytest.param("maybe or 'draft'", ["Phase"], id="or-member"),
        pytest.param("maybe or fallback()", [], id="or-open-fallback"),
    ],
)
def test_resolves_calls_and_branches(argument: str, expected: list[str]) -> None:
    source = _BINDING + (
        "def choose() -> Phase: return 'draft'\n"
        "async def load() -> Phase: return 'draft'\n"
        "def store(phase: str | None) -> None: ...\n"
        "async def forward(phase: Phase, maybe: Phase | None, flag: bool) -> None:\n"
        f"    chosen = choose()\n    store({argument})\n"
    )
    findings = NoErasedLiteralArgument().check(Path("app/store.py"), source)
    assert [item.message.split("receives `", 1)[1].split("`", 1)[0] for item in findings] == expected


@pytest.mark.parametrize(("fallback", "reported"), [("'draft'", True), ("None", False)])
def test_or_fallback_drops_the_none_of_its_tested_value(fallback: str, *, reported: bool) -> None:
    source = _BINDING + (
        "def store(phase: str) -> None: ...\n"
        f"def forward(maybe: Phase | None) -> None:\n    store(maybe or {fallback})\n"
    )
    assert bool(NoErasedLiteralArgument().check(Path("app/store.py"), source)) is reported


def test_ignores_test_modules() -> None:
    assert _check("def run(side: BerthSide) -> None:\n    assign(side)\n", "tests/test_berths.py") == []


def test_finding_names_the_slot_and_literal_as_an_error() -> None:
    [finding] = NoErasedLiteralArgument().check(
        Path("app/berths.py"), _RECORDS + "def run(side: BerthSide) -> None:\n    assign(side)\n"
    )
    assert finding.severity is Severity.ERROR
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


_BINDING = """\
from typing import Literal

type Phase = Literal["draft", "final"]

def fallback() -> str:
    return input()

"""


@pytest.mark.parametrize(
    ("call", "default", "column"),
    [
        ("store(phase, phase=freeform)", "", 11),
        ("store(freeform, phase=phase)", "", None),
        ("store(phase=phase)", ' = "draft"', None),
        ("store(phase, phase=level)", "", 11),
    ],
)
def test_call_binding_positional_only_keywords(call: str, default: str, column: int | None) -> None:
    source = _BINDING + (
        'type Level = Literal["high", "low"]\n'
        f"def store(phase: str{default}, /, **extras: str) -> None: ...\n"
        "def forward(phase: Phase, freeform: str, level: Level) -> None:\n"
        f"    {call}\n"
    )
    findings = NoErasedLiteralArgument().check(Path("app/store.py"), source)
    assert [(finding.line, finding.col) for finding in findings] == ([] if column is None else [(11, column)])


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def store(phase: str = fallback()) -> None: ...\n    store(phase)\n    store()", id="omitted"),
        pytest.param("def store(phase: str = fallback()) -> None: ...\n    store(phase)", id="always-explicit"),
        pytest.param("def store(phase: str = fallback(), /) -> None: ...\n    store(phase)\n    store()", id="posonly"),
        pytest.param(
            "def store(*, phase: str = fallback()) -> None: ...\n    store(phase=phase)\n    store()", id="kwonly"
        ),
    ],
)
def test_call_binding_open_function_default(body: str) -> None:
    declaration, _, calls = body.partition("\n")
    source = _BINDING + declaration + "\ndef forward(phase: Phase) -> None:\n" + calls
    assert NoErasedLiteralArgument().check(Path("app/store.py"), source) == []


@pytest.mark.parametrize(
    ("decorator", "parameters", "caller", "target"),
    [
        ("", "self, ", "def forward(self, phase: Phase) -> None:", "self.store"),
        ("    @staticmethod\n", "", "def forward(self, phase: Phase) -> None:", "self.store"),
        ("    @classmethod\n", "cls, ", "@classmethod\n    def forward(cls, phase: Phase) -> None:", "cls.store"),
        ("", "self, ", "def forward(self, phase: Phase) -> None:", "Record"),
    ],
)
def test_call_binding_open_method_default(decorator: str, parameters: str, caller: str, target: str) -> None:
    name = "__init__" if target == "Record" else "store"
    source = _BINDING + (
        "class Record:\n"
        f"{decorator}    def {name}({parameters}phase: str = fallback()) -> None: ...\n"
        f"    {caller}\n"
        f"        {target}(phase)\n"
        f"        {target}()\n"
    )
    assert NoErasedLiteralArgument().check(Path("app/store.py"), source) == []


def test_call_binding_resolves_aliased_receiver_default_in_its_module(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/receiver.py": _BINDING + "def store(phase: str = fallback()) -> None: ...\n",
        "app/caller.py": (
            "from app.receiver import Phase, store as send\n"
            "def forward(phase: Phase) -> None:\n"
            "    def fallback() -> Phase:\n"
            "        return 'draft'\n"
            "    send(phase)\n"
            "    send()\n"
            "    fallback()\n"
        ),
    }
    assert _analyze(tmp_path, files) == []


@pytest.mark.parametrize(
    ("annotation", "default"),
    [("str", "'draft'"), ("str | None", "None"), ("str", "closed()")],
)
def test_call_binding_closed_defaults_and_unrelated_open_default(annotation: str, default: str) -> None:
    source = _BINDING + (
        "def closed() -> Phase:\n"
        "    return 'draft'\n"
        f"def store(phase: {annotation} = {default}, *, note: str = fallback()) -> None: ...\n"
        "def forward(phase: Phase) -> None:\n"
        "    store(phase)\n"
        "    store()\n"
    )
    [finding] = NoErasedLiteralArgument().check(Path("app/store.py"), source)
    assert (finding.line, finding.col) == (12, 11)


@pytest.mark.parametrize(
    ("signature", "calls", "columns"),
    [
        ("phase: str", "store(phase)\n    store(phase=freeform)", []),
        ("phase: str", "store(phase)\n    store(*items)", []),
        ("phase: str", "store(phase)\n    store(**named)", []),
        ("*, phase: str", "store(phase=phase)\n    store(**named)", []),
        ("*args: str, phase: str", "store(*items, phase=phase)", [25]),
        ("phase: str, /, **extras: str", "store(phase, **named)", [11]),
    ],
)
def test_call_binding_opaque_and_explicit_peers(signature: str, calls: str, columns: list[int]) -> None:
    source = _BINDING + (
        f"def store({signature}) -> None: ...\n"
        "def forward(phase: Phase, freeform: str, items: tuple[str], named: dict[str, str]) -> None:\n"
        f"    {calls}\n"
    )
    findings = NoErasedLiteralArgument().check(Path("app/store.py"), source)
    assert [(finding.line, finding.col) for finding in findings] == [(10, column) for column in columns]


def test_call_binding_ignores_calls_to_shadowed_receiver() -> None:
    source = _BINDING + (
        "from collections.abc import Callable\n"
        "def store(phase: str) -> None: ...\n"
        "def forward(phase: Phase) -> None:\n"
        "    store(phase)\n"
        "def dispatch(store: Callable[[str], None], freeform: str, items: tuple[str]) -> None:\n"
        "    store(freeform)\n"
        "    store(*items)\n"
    )
    [finding] = NoErasedLiteralArgument().check(Path("app/store.py"), source)
    assert (finding.line, finding.col) == (11, 11)


def test_call_binding_tracks_opaque_peers_for_own_static_method() -> None:
    source = _BINDING + (
        "class Record:\n"
        "    @staticmethod\n"
        "    def store(phase: str) -> None: ...\n"
        "    def forward(self, phase: Phase, items: tuple[str]) -> None:\n"
        "        self.store(phase)\n"
        "        self.store(*items)\n"
    )
    assert NoErasedLiteralArgument().check(Path("app/store.py"), source) == []


@pytest.mark.parametrize(
    ("declaration", "value", "expected"),
    [
        ("    current: Phase = closed()\n", "current", 13),
        ("    current: Phase = phases[key]\n", "current", 13),
        ("", "CURRENT", 12),
        ("    CURRENT: str = fallback()\n", "CURRENT", None),
        ("    current: str = phases[key]\n", "current", None),
        ("    current: Phase = closed()\n    current = closed()\n", "current", None),
    ],
)
def test_call_binding_uses_stable_local_and_module_annotations(
    declaration: str, value: str, expected: int | None
) -> None:
    source = _BINDING + (
        "def closed() -> Phase: return 'draft'\n"
        "CURRENT: Phase = 'draft'\n"
        "def store(phase: str) -> None: ...\n"
        "def forward(phases: dict[str, Phase], key: str) -> None:\n"
        f"{declaration}    store({value})\n"
    )
    findings = NoErasedLiteralArgument().check(Path("app/store.py"), source)
    assert [(finding.line, finding.col) for finding in findings] == ([] if expected is None else [(expected, 11)])


@pytest.mark.parametrize(
    "fields",
    [
        "    phase: str\n    def __init__(self, other: Phase) -> None:\n        self.phase = fallback()\n",
        "    phase: str = field(default='draft', kw_only=True)\n    other: Phase = 'draft'\n",
    ],
)
def test_call_binding_uses_actual_dataclass_positional_slot(fields: str) -> None:
    source = _BINDING + (
        "from dataclasses import dataclass, field\n"
        "@dataclass\n"
        "class Record:\n"
        f"{fields}"
        "def forward(phase: Phase) -> Record:\n"
        "    return Record(phase)\n"
    )
    assert NoErasedLiteralArgument().check(Path("app/store.py"), source) == []


def test_call_binding_dataclass_still_binds_positional_and_keyword_fields() -> None:
    source = _BINDING + (
        "from dataclasses import dataclass, field\n"
        "@dataclass\n"
        "class Record:\n"
        "    phase: str = field(default='draft', kw_only=True)\n"
        "    other: str = 'draft'\n"
        "def forward(phase: Phase) -> Record:\n"
        "    return Record(phase, phase=phase)\n"
    )
    findings = NoErasedLiteralArgument().check(Path("app/store.py"), source)
    assert sorted((finding.line, finding.col) for finding in findings) == [(14, 19), (14, 32)]


@pytest.mark.parametrize(
    ("body", "recommendations"),
    [
        pytest.param(
            "def store(phase: str = 'archive') -> None: ...\ndef forward(phase: Phase) -> None: store(phase)\n",
            [],
            id="incompatible-callable-constant-default",
        ),
        pytest.param(
            "def retired() -> Literal['archive', 'retired']: return 'archive'\n"
            "def store(phase: str = retired()) -> None: ...\n"
            "def forward(phase: Phase) -> None: store(phase)\n",
            [],
            id="incompatible-callable-return-default",
        ),
        pytest.param(
            "def choose() -> Literal['draft']: return 'draft'\n"
            "def store(phase: str = choose()) -> None: ...\n"
            "def forward(phase: Phase) -> None: store(phase)\n",
            ["Phase"],
            id="callable-default-subset",
        ),
        pytest.param(
            "def store(phase: str) -> None: ...\n"
            "def forward(phase: Phase) -> None:\n    store(phase)\n    store('archive')\n",
            [],
            id="incompatible-constant-peer",
        ),
        pytest.param(
            "def store(phase: str) -> None: ...\n"
            "def forward(phase: Phase, peer: Literal['archive', 'retired']) -> None:\n"
            "    store(phase)\n    store(peer)\n",
            [],
            id="incompatible-typed-peers",
        ),
        pytest.param(
            "def store(phase: str) -> None: ...\n"
            "def forward(phase: Phase, peer: Literal['draft', 'final', 'retired']) -> None:\n"
            "    store(phase)\n    store(peer)\n",
            ["Literal['draft', 'final', 'retired']"],
            id="only-covering-domain-recommended",
        ),
        pytest.param(
            "def store(phase: str | None = None) -> None: ...\n"
            "def forward(phase: Phase) -> None:\n    store(phase)\n    store('draft')\n    store(None)\n",
            ["Phase"],
            id="compatible-constant-and-optional-none",
        ),
        pytest.param("def store(phase: str) -> None: ...\nstore('draft')\nstore('final')\n", [], id="constants-alone"),
    ],
)
def test_call_binding_checks_the_recommended_domain(body: str, recommendations: list[str]) -> None:
    findings = NoErasedLiteralArgument().check(Path("app/store.py"), _BINDING + body)
    assert [item.message.split("receives `", 1)[1].split("`", 1)[0] for item in findings] == recommendations


@pytest.mark.parametrize(
    ("layout", "field", "report"),
    [
        pytest.param("@dataclass\nclass Event", "fallback()", False, id="dataclass-open-default"),
        pytest.param("@dataclass\nclass Event", "'draft'", True, id="dataclass-compatible-default"),
        pytest.param("@dataclass\nclass Event", "field(default='archive')", False, id="dataclass-wrapper-default"),
        pytest.param("@dataclass\nclass Event", "field(repr=False)", True, id="dataclass-required-field"),
        pytest.param("@dataclass\nclass Event", "field(default_factory=fallback)", False, id="dataclass-open-factory"),
        pytest.param("@dataclass\nclass Event", "field(default_factory=closed)", True, id="dataclass-closed-factory"),
        pytest.param("class Event(NamedTuple)", "'archive'", False, id="named-tuple-incompatible-default"),
        pytest.param("class Event(NamedTuple)", "'draft'", True, id="named-tuple-compatible-default"),
        pytest.param("class Event(BaseModel)", "fallback()", False, id="pydantic-open-default"),
        pytest.param("class Event(BaseModel)", "Field('archive')", False, id="pydantic-positional-default"),
        pytest.param("class Event(BaseModel)", "Field(description='Event phase')", True, id="pydantic-required-field"),
        pytest.param("class Event(BaseModel)", "Field(default_factory=closed)", True, id="pydantic-closed-factory"),
    ],
)
def test_call_binding_checks_the_generated_constructor_domain(layout: str, field: str, report: bool) -> None:
    source = _BINDING + (
        "from dataclasses import dataclass, field\n"
        "from typing import NamedTuple\n"
        "from pydantic import BaseModel, Field\n"
        "def closed() -> Phase: return 'draft'\n"
        f"{layout}:\n    phase: str = {field}\n"
        "def forward(phase: Phase) -> Event: return Event(phase=phase)\n"
    )
    findings = NoErasedLiteralArgument().check(Path("app/store.py"), source)
    assert [item.code for item in findings] == (["SARJ742"] if report else [])


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        pytest.param("Field(default='archive')", [], id="field-with-incompatible-default"),
        pytest.param("Field(description='Event phase')", ["SARJ742"], id="required-field-metadata"),
    ],
)
def test_call_binding_checks_pydantic_annotated_field_defaults(metadata: str, expected: list[str]) -> None:
    source = _BINDING + (
        "from typing import Annotated\n"
        "from pydantic import BaseModel, Field\n"
        f"class Event(BaseModel):\n    phase: Annotated[str, {metadata}]\n"
        "def forward(phase: Phase) -> Event: return Event(phase=phase)\n"
    )
    assert [item.code for item in NoErasedLiteralArgument().check(Path("app/store.py"), source)] == expected
