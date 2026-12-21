from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_erased_nominal_argument import NoErasedNominalArgument


_RECORDS = """\
from typing import NewType
from uuid import UUID

from pydantic import BaseModel

DockId = NewType("DockId", str)
BayId = NewType("BayId", int)
VisitId = NewType("VisitId", UUID)
CraneId = NewType("CraneId", str)


class Adoption(BaseModel):
    dock_id: DockId | None = None
    bay_id: BayId | None = None
    crane_id: CraneId
    label: str


class Visit(BaseModel):
    id: VisitId
    dock_id: DockId


class DockConfig(BaseModel):
    dock_id: str | None = None
    note: str = ""


def reserve(dock_id: str) -> None: ...


def open_bay(bay_id: int) -> None: ...


def track(visit_id: UUID) -> None: ...


def report(resource_id: str) -> None: ...
"""


def _check(body: str, path: str = "app/docks.py") -> list[str]:
    return [item.message for item in NoErasedNominalArgument().check(Path(path), _RECORDS + body)]


def test_documented_examples() -> None:
    assert verify_native_rule(NoErasedNominalArgument, analyze) == 2


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def run(visit: Visit) -> None:\n    reserve(visit.dock_id)\n", id="module-function-str"),
        pytest.param("def run(visit: Visit) -> None:\n    track(visit.id)\n", id="uuid-carrier"),
        pytest.param(
            "def run(adoption: Adoption) -> None:\n    if adoption.bay_id is not None:\n        open_bay(adoption.bay_id)\n",
            id="guarded-optional-int",
        ),
        pytest.param(
            "def run(adoption: Adoption) -> DockConfig:\n    return DockConfig(dock_id=adoption.dock_id)\n",
            id="optional-into-optional-field",
        ),
        pytest.param(
            "class Yard:\n"
            "    def run(self, adoption: Adoption) -> None:\n"
            "        if adoption.dock_id is not None:\n"
            "            self._require(adoption.dock_id, known=set())\n\n"
            "    @staticmethod\n"
            "    def _require(dock_id: str, *, known: set[str]) -> None: ...\n",
            id="own-static-method",
        ),
        pytest.param(
            "class Yard:\n"
            "    async def run(self, visit: Visit) -> None:\n"
            "        await self._require(visit.dock_id)\n\n"
            "    async def _require(self, dock_id: str) -> None: ...\n",
            id="own-instance-method",
        ),
        pytest.param(
            "def run(dock_id: DockId) -> None:\n    current = dock_id\n    reserve(current)\n", id="local-of-param"
        ),
        pytest.param(
            "def run(visits: list[Visit]) -> None:\n    for visit in visits:\n        reserve(visit.dock_id)\n",
            id="loop-over-typed-list-parameter",
        ),
        pytest.param(
            "def load() -> list[Visit]: ...\n\n\ndef run() -> None:\n    for visit in load():\n        reserve(visit.dock_id)\n",
            id="loop-over-returned-list",
        ),
        pytest.param(
            "async def load() -> list[Visit]: ...\n\n\nasync def run() -> None:\n"
            "    rows = await load()\n    for visit in rows[:10]:\n        reserve(visit.dock_id)\n",
            id="loop-over-sliced-awaited-list",
        ),
        pytest.param(
            "class Page(BaseModel):\n    visits: list[Visit]\n\n\n"
            "def run(page: Page) -> None:\n    for visit in page.visits:\n        reserve(visit.dock_id)\n",
            id="loop-over-model-list-field",
        ),
        pytest.param(
            "def run(visits: list[Visit]) -> list[DockConfig]:\n"
            "    return [DockConfig(dock_id=visit.dock_id) for visit in visits]\n",
            id="comprehension-over-typed-list",
        ),
        pytest.param(
            "async def load() -> list[Visit]: ...\n\n\nasync def run() -> None:\n"
            "    visits = await load()\n    _ = {visit.id: reserve(visit.dock_id) for visit in visits}\n",
            id="dict-comprehension-over-awaited-list",
        ),
    ],
)
def test_reports_nominal_id_passed_to_bare_slot(body: str) -> None:
    [message] = _check(body)
    assert "annotate it" in message


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def run(visit: Visit) -> None:\n    reserve(str(visit.dock_id))\n", id="stringified-left-to-775"),
        pytest.param(
            "def run(visit: Visit) -> DockConfig:\n    return DockConfig(note=visit.dock_id)\n", id="not-an-id-slot"
        ),
        pytest.param("def run(adoption: Adoption) -> None:\n    reserve(adoption.label)\n", id="raw-source"),
        pytest.param(
            "def run(visit: Visit, adoption: Adoption) -> None:\n"
            "    report(visit.dock_id)\n"
            "    report(adoption.crane_id)\n",
            id="slot-receives-two-id-types",
        ),
        pytest.param(
            "def run(visit: Visit, adoption: Adoption) -> None:\n"
            "    reserve(visit.dock_id)\n"
            "    reserve(adoption.label)\n",
            id="slot-also-receives-raw-text",
        ),
        pytest.param(
            'def run(visit: Visit) -> None:\n    reserve(visit.dock_id)\n    reserve("dock-7")\n',
            id="slot-also-receives-a-literal",
        ),
        pytest.param(
            "def run(visit: Visit, adoption: Adoption) -> None:\n"
            "    reserve(visit.dock_id)\n"
            "    reserve(str(adoption.crane_id))\n",
            id="slot-also-receives-another-id-converted",
        ),
        pytest.param("def run(adoption: Adoption) -> None:\n    reserve(adoption.dock_id)\n", id="unguarded-optional"),
        pytest.param("def run(visit: Visit) -> None:\n    reserve(visit.id)\n", id="other-carrier"),
        pytest.param(
            "def keep(dock_id: DockId) -> None: ...\n\n\ndef run(visit: Visit) -> None:\n    keep(visit.dock_id)\n",
            id="already-nominal-slot",
        ),
        pytest.param(
            "class Yard:\n"
            "    def run(self, visit: Visit) -> None:\n"
            "        self._require(visit.dock_id)\n\n"
            "    @property\n"
            "    def _require(self) -> object: ...\n",
            id="decorated-method",
        ),
        pytest.param(
            "def run(visits: list[Visit] | None) -> None:\n    for visit in visits or []:\n        reserve(visit.dock_id)\n",
            id="loop-over-optional-list",
        ),
        pytest.param(
            "def run(visits: list[Visit | Adoption]) -> None:\n    for visit in visits:\n        reserve(visit.dock_id)\n",
            id="loop-over-list-of-union",
        ),
        pytest.param(
            "def run(visits: dict[str, Visit]) -> None:\n    for visit in visits:\n        reserve(visit)\n",
            id="loop-over-mapping-keys",
        ),
        pytest.param(
            "def run(visits) -> None:\n    for visit in visits:\n        reserve(visit.dock_id)\n",
            id="loop-over-unannotated",
        ),
    ],
)
def test_ignores_typed_converted_or_shared_slots(body: str) -> None:
    assert _check(body) == []


def test_ignores_test_modules() -> None:
    assert _check("def run(visit: Visit) -> None:\n    reserve(visit.dock_id)\n", "tests/test_docks.py") == []


def test_finding_names_the_slot_and_type_as_an_error() -> None:
    [finding] = NoErasedNominalArgument().check(
        Path("app/docks.py"), _RECORDS + "def run(visit: Visit) -> None:\n    reserve(visit.dock_id)\n"
    )
    assert finding.severity is Severity.ERROR
    assert "`reserve` parameter `dock_id` is `str`" in finding.message
    assert "`DockId`" in finding.message


_QUEUE = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/__init__.py": "",
    "app/ids.py": (
        "from typing import NewType\nfrom uuid import UUID\n\n"
        'RunId = NewType("RunId", str)\nSweepId = NewType("SweepId", str)\nProbeId = NewType("ProbeId", UUID)\n'
    ),
    "app/queue.py": (
        "from dataclasses import dataclass\nfrom uuid import UUID\n\n\n"
        "@dataclass\nclass QueueItem:\n    job_id: str\n\n\n"
        "class JobMissingError(Exception):\n"
        "    def __init__(self, job_id: UUID) -> None:\n"
        "        super().__init__(job_id)\n"
        "        self.job_id = job_id\n"
    ),
    "app/runs.py": (
        "from app.ids import ProbeId, RunId\nfrom app.queue import JobMissingError, QueueItem\n\n\n"
        "def enqueue(run_id: RunId) -> QueueItem:\n    return QueueItem(job_id=run_id)\n\n\n"
        "def missing(probe_id: ProbeId) -> JobMissingError:\n    return JobMissingError(probe_id)\n"
    ),
}


_TEST_WRITER = (
    "from uuid import uuid4\n\nfrom app.queue import JobMissingError, QueueItem\n\n\n"
    'def test_item() -> None:\n    assert QueueItem(job_id="raw") and JobMissingError(uuid4())\n'
)


def _analyze(tmp_path: Path, files: dict[str, str]) -> list[str]:
    paths: list[Path] = []
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        paths.append(path)
    return sorted(f"{item.path.name}:{item.line}" for item in analyze([NoErasedNominalArgument.id], paths))


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        pytest.param("", [], id="single-writer"),
        pytest.param(
            "from app.ids import ProbeId, RunId\nfrom app.queue import JobMissingError, QueueItem as Item\n\n\n"
            "def retry(run_id: RunId, probe_id: ProbeId) -> None:\n"
            "    print(Item(job_id=run_id), JobMissingError(probe_id))\n",
            ["retry.py:6", "retry.py:6"],
            id="same-id-from-another-module",
        ),
        pytest.param(
            "from app.ids import ProbeId\nfrom app.queue import JobMissingError, QueueItem\n\n\n"
            "def retry(probe_id: ProbeId) -> None:\n    print(QueueItem(job_id=lookup()), JobMissingError(probe_id))\n",
            ["retry.py:6"],
            id="unresolved-writer",
        ),
    ],
)
def test_reports_slot_every_writer_feeds_one_id(tmp_path: Path, other: str, expected: list[str]) -> None:
    files = {**_QUEUE, "app/retry.py": other, "tests/test_queue.py": _TEST_WRITER}
    assert _analyze(tmp_path, files) == sorted([*expected, "runs.py:6", "runs.py:10"])


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(
            "from app.ids import SweepId\nfrom app.queue import QueueItem\n\n\n"
            "def sweep(sweep_id: SweepId) -> QueueItem:\n    return QueueItem(job_id=sweep_id)\n",
            id="another-id-type",
        ),
        pytest.param(
            "from app.ids import SweepId\nfrom app.queue import QueueItem\n\n\n"
            "def sweep(sweep_id: SweepId) -> QueueItem:\n    return QueueItem(job_id=str(sweep_id))\n",
            id="converted-value",
        ),
        pytest.param(
            "from app.queue import QueueItem\n\n\ndef sweep(job_id: str) -> QueueItem:\n    return QueueItem(job_id=job_id)\n",
            id="carrier-parameter",
        ),
        pytest.param(
            "from app.queue import QueueItem\n\n\ndef sweep(item: QueueItem, raw: str) -> None:\n    item.job_id = raw\n",
            id="field-assignment",
        ),
    ],
)
def test_ignores_record_field_other_modules_feed_other_values(tmp_path: Path, other: str) -> None:
    assert _analyze(tmp_path, {**_QUEUE, "app/sweep.py": other}) == ["runs.py:10"]


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(
            "from uuid import UUID\n\nfrom app.queue import JobMissingError\n\n\n"
            "def load(job_id: UUID) -> None:\n    raise JobMissingError(job_id)\n",
            id="carrier-parameter",
        ),
        pytest.param(
            "from uuid import UUID\n\nfrom app.queue import JobMissingError\n\n\n"
            "def load(raw: str) -> None:\n    raise JobMissingError(UUID(raw))\n",
            id="uuid-constructor",
        ),
    ],
)
def test_ignores_constructor_parameter_other_modules_feed_plain_values(tmp_path: Path, other: str) -> None:
    assert _analyze(tmp_path, {**_QUEUE, "app/load.py": other}) == ["runs.py:6"]


def test_reports_slot_named_for_its_id_although_another_module_passes_raw_values(tmp_path: Path) -> None:
    files = {
        **_QUEUE,
        "app/publish.py": "def publish(run_id: str) -> None: ...\n",
        "app/start.py": (
            "from app.ids import RunId\nfrom app.publish import publish\n\n\n"
            "def start(run_id: RunId) -> None:\n    publish(run_id)\n"
        ),
        "app/load.py": "from app.publish import publish\n\n\ndef load(raw: str) -> None:\n    publish(raw)\n",
    }
    assert _analyze(tmp_path, files) == ["runs.py:10", "runs.py:6", "start.py:6"]


def test_ignores_inherited_field_a_subclass_caller_feeds_another_id(tmp_path: Path) -> None:
    files = {
        **_QUEUE,
        "app/items.py": (
            "from app.ids import RunId\nfrom app.queue import QueueItem\n\n\n"
            "class RetryItem(QueueItem):\n    attempt: int\n\n\n"
            "def retry(run_id: RunId) -> RetryItem:\n    return RetryItem(job_id=run_id, attempt=1)\n"
        ),
        "app/sweep.py": (
            "from app.ids import SweepId\nfrom app.items import RetryItem\n\n\n"
            "def sweep(sweep_id: SweepId) -> RetryItem:\n    return RetryItem(job_id=sweep_id, attempt=1)\n"
        ),
    }
    assert _analyze(tmp_path, files) == ["runs.py:10"]


_CLIENT_FACTORY = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/__init__.py": "",
    "app/ids.py": (
        'from typing import NewType\n\nCallId = NewType("CallId", str)\nSessionId = NewType("SessionId", str)\n'
    ),
    "app/context.py": (
        "from __future__ import annotations\n"
        "from typing import TYPE_CHECKING\n\n"
        "if TYPE_CHECKING:\n    from app.ids import CallId\n\n"
        "def current_call() -> CallId | None: ...\n"
    ),
    "app/gateway.py": (
        "from typing import Self\n\n"
        "class Gateway:\n"
        "    @classmethod\n"
        "    def create(cls, endpoint: str, *, call_id: str | None) -> Self: ...\n"
    ),
    "app/agent.py": (
        "from app.gateway import Gateway as Client\n"
        "from app.context import current_call\n\n"
        'def connect() -> Client:\n    return Client.create("gateway", call_id=current_call())\n'
    ),
}


def test_reports_optional_nominal_result_passed_to_imported_classmethod(tmp_path: Path) -> None:
    assert _analyze(tmp_path, _CLIENT_FACTORY) == ["agent.py:5"]
    [finding] = analyze([NoErasedNominalArgument.id], [tmp_path / "app"])
    assert "annotate it `CallId | None`" in finding.message


@pytest.mark.parametrize(
    "suffix",
    [
        pytest.param(
            "from app.ids import SessionId\n"
            "def connect(session_id: SessionId) -> Gateway:\n"
            '    return Gateway.create("gateway", call_id=session_id)\n',
            id="other-nominal-id",
        ),
        pytest.param("Gateway.create = delegate\n", id="dynamic-rebinding"),
    ],
)
def test_imported_classmethod_with_competing_writer_or_binding_abstains(tmp_path: Path, suffix: str) -> None:
    files = {**_CLIENT_FACTORY, "app/gateway.py": f"{_CLIENT_FACTORY['app/gateway.py']}\n{suffix}"}
    assert _analyze(tmp_path, files) == []


def test_imported_classmethod_with_rebound_caller_alias_abstains(tmp_path: Path) -> None:
    caller = _CLIENT_FACTORY["app/agent.py"].replace("def connect", "Client.create = delegate\n\ndef connect")
    assert _analyze(tmp_path, {**_CLIENT_FACTORY, "app/agent.py": caller}) == []


def test_imported_classmethod_with_shared_wire_key_abstains(tmp_path: Path) -> None:
    files = {name: source.replace("call_id", "resource_id") for name, source in _CLIENT_FACTORY.items()}
    files["app/transport.py"] = (
        "from app.gateway import Gateway\n\n"
        'def connect(wire_key: str) -> Gateway:\n    return Gateway.create("gateway", resource_id=wire_key)\n'
    )
    assert _analyze(tmp_path, files) == []


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        pytest.param("@classmethod", "@overload\n    @classmethod", id="unknown-method-decorator"),
        pytest.param("@classmethod", "@staticmethod", id="non-classmethod"),
        pytest.param("    @classmethod", "    classmethod = custom\n    @classmethod", id="shadowed-decorator"),
        pytest.param("class Gateway:", "class Gateway:\n    create = alternate", id="ambiguous-slot"),
    ],
)
def test_imported_classmethod_requires_unambiguous_runtime_contract(
    tmp_path: Path, original: str, replacement: str
) -> None:
    factory = _CLIENT_FACTORY["app/gateway.py"].replace(original, replacement)
    assert _analyze(tmp_path, {**_CLIENT_FACTORY, "app/gateway.py": factory}) == []


def test_swapped_none_guard_and_final_own_method_with_posonly_self(tmp_path: Path) -> None:
    source = (
        "from typing import NewType, final\n\n"
        'CarrierId = NewType("CarrierId", str)\n\n\n'
        "class Dispatcher:\n"
        "    def dispatch(self, /, carrier_id: CarrierId | None) -> None:\n"
        "        if None is not carrier_id:\n"
        "            self._record(carrier_id)\n\n"
        "    @final\n"
        "    def _record(self, carrier_id: str) -> None:\n"
        "        print(carrier_id)\n"
    )
    assert _analyze(tmp_path, {"app/dispatch.py": source}) == ["dispatch.py:9"]


def test_early_exit_else_assert_and_conditional_guards(tmp_path: Path) -> None:
    source = (
        "from typing import NewType\n\n"
        'CarrierId = NewType("CarrierId", str)\n\n\n'
        "def record(carrier_id: str) -> None:\n    print(carrier_id)\n\n\n"
        "def early_return(carrier_id: CarrierId | None) -> None:\n"
        "    if carrier_id is None:\n        return\n"
        "    record(carrier_id)\n\n\n"
        "def else_branch(carrier_id: CarrierId | None) -> None:\n"
        "    if not carrier_id:\n        pass\n"
        "    else:\n        record(carrier_id)\n\n\n"
        "def asserted(carrier_id: CarrierId | None) -> None:\n"
        "    assert None is not carrier_id\n"
        "    record(carrier_id)\n\n\n"
        "def ternary(carrier_id: CarrierId | None) -> None:\n"
        "    record(carrier_id) if carrier_id is not None else None\n"
    )
    assert _analyze(tmp_path, {"app/dispatch.py": source}) == [
        "dispatch.py:13",
        "dispatch.py:20",
        "dispatch.py:25",
        "dispatch.py:29",
    ]


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        pytest.param("dock_id is not None and matches(dock_id)", 1, id="and-present"),
        pytest.param("dock_id is None or matches(dock_id)", 1, id="or-absent"),
        pytest.param("dock_id is not None and matches(dock_id=dock_id)", 1, id="keyword-argument"),
        pytest.param("dock_id is not None and Gate(dock_id)", 1, id="constructor"),
        pytest.param("dock_id is None and matches(dock_id)", 0, id="and-absent"),
        pytest.param("matches(dock_id) or dock_id is None", 0, id="guard-after-call"),
        pytest.param("dock_id and matches(dock_id)", 0, id="truthiness-can-call-user-code"),
        pytest.param("not dock_id or matches(dock_id)", 0, id="negated-truthiness"),
        pytest.param("lookup() is not None and matches(lookup())", 0, id="repeated-call"),
        pytest.param(
            "adoption.dock_id is not None and (setattr(adoption, 'dock_id', None) is None and matches(adoption.dock_id))",
            0,
            id="intervening-write",
        ),
    ],
)
def test_short_circuit_presence_guards(condition: str, expected: int) -> None:
    source = f"""\
def matches(dock_id: str) -> bool: ...

def lookup() -> DockId | None: ...

class Gate:
    def __init__(self, dock_id: str) -> None: ...

def run(dock_id: DockId | None, adoption: Adoption) -> bool | Gate:
    return {condition}
"""
    assert len(_check(source)) == expected


def test_short_circuit_in_a_custom_class_namespace_abstains() -> None:
    source = """\
def matches(dock_id: str) -> bool: ...
def lookup() -> DockId | None: ...

class Namespace(dict[str, object]):
    def __getitem__(self, name: str) -> object:
        if name == "matches":
            self["dock_id"] = None
        return super().__getitem__(name)

class Meta(type):
    @classmethod
    def __prepare__(cls, name: str, bases: tuple[type, ...]) -> Namespace:
        return Namespace()

class Base(metaclass=Meta):
    pass

class Derived(Base):
    dock_id: DockId | None = lookup()
    ok = dock_id is not None and matches(dock_id)

def nested(dock_id: DockId | None) -> object:
    class Nested(Base):
        ok = dock_id is not None and matches(dock_id)
    return Nested.ok
"""
    assert _check(source) == []


def test_qualified_builtins_carrier_slot(tmp_path: Path) -> None:
    files = {
        "pyproject.toml": '[project]\nname = "example"\n',
        "app/__init__.py": "",
        "app/ids.py": 'from typing import NewType\nCarrierId = NewType("CarrierId", str)\n',
        "app/dispatch.py": (
            "import builtins\nfrom app.ids import CarrierId\n\n\n"
            "def record(carrier_id: builtins.str) -> None:\n    print(carrier_id)\n\n\n"
            "def send(carrier_id: CarrierId) -> None:\n    record(carrier_id)\n"
        ),
    }
    assert _analyze(tmp_path, files) == ["dispatch.py:10"]
