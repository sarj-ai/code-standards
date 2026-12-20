from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_erased_numeric_bound import NoErasedNumericBound


_IMPORTS = (
    "from dataclasses import dataclass\n"
    "from typing import Annotated, NamedTuple\n"
    "from pydantic import BaseModel, Field, NonNegativeInt, PositiveInt, conint\n"
)


def _analyze(tmp_path: Path, files: dict[str, str]) -> list[str]:
    paths: list[Path] = []
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        paths.append(path)
    diagnostics = analyze([NoErasedNumericBound.id], paths)
    assert all(diagnostic.severity is Severity.ERROR for diagnostic in diagnostics)
    return [diagnostic.message for diagnostic in diagnostics]


def test_documented_examples() -> None:
    verify_native_rule(NoErasedNumericBound, analyze)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: PositiveInt\n"
            + "@dataclass\nclass Booking:\n    seats: int\n"
            + "def book(plan: Plan) -> Booking:\n    return Booking(seats=plan.seats)\n",
            id="parameter-receiver",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: Annotated[int, Field(ge=1, le=9)]\n"
            + "class Booking(NamedTuple):\n    seats: int | None\n"
            + "def book(raw: str) -> Booking:\n    plan = Plan.model_validate_json(raw)\n    return Booking(seats=plan.seats)\n",
            id="model-validate-local-annotated-bound",
        ),
        pytest.param(
            _IMPORTS
            + "type Seats = Annotated[int, Field(ge=1)]\n"
            + "class Plan(BaseModel):\n    seats: Seats\n"
            + "class Booking(BaseModel):\n    seats: int\n"
            + "class Desk:\n    plan: Plan\n    def booking(self) -> Booking:\n        return Booking(seats=self.plan.seats)\n",
            id="self-field-alias",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: conint(ge=0) = 0\n"
            + "class Plans(BaseModel):\n    items: list[Plan]\n"
            + "@dataclass\nclass Booking:\n    seats: int\n"
            + "def book(plans: Plans) -> list[Booking]:\n    return [Booking(seats=plan.seats) for plan in plans.items]\n",
            id="comprehension-over-list-field",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: int = Field(default=1, ge=1)\n"
            + "class Plans(BaseModel):\n    by_name: dict[str, Plan]\n"
            + "@dataclass\nclass Booking:\n    seats: float\n"
            + "def book(plans: Plans) -> list[Booking]:\n    found = []\n"
            + "    for plan in plans.by_name.values():\n        found.append(Booking(seats=plan.seats))\n    return found\n",
            id="field-default-bound-over-values",
        ),
        pytest.param(
            _IMPORTS
            + "type Port = Annotated[NonNegativeInt, Field(le=65_535)]\n"
            + "class Listener(BaseModel):\n    port: Port\n"
            + "class Booking(NamedTuple):\n    seats: int\n"
            + "def book(listener: Listener | None) -> Booking | None:\n"
            + "    return Booking(seats=listener.port) if listener else None\n",
            id="alias-over-pydantic-type",
        ),
        pytest.param(
            _IMPORTS
            + "type Port = Annotated[NonNegativeInt, Field(le=65_535)]\n"
            + "class Listener(BaseModel):\n    port: Port = 0\n"
            + "class Booking(NamedTuple):\n    seats: int\n"
            + "def book(listeners: list[Listener]) -> list[Booking]:\n"
            + "    return [Booking(seats=listener.port) for listener in listeners]\n",
            id="comprehension-over-list-parameter",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: PositiveInt\n"
            + "@dataclass\nclass Booking:\n    seats: int\n"
            + "def book(by_name: dict[str, Plan]) -> list[Booking]:\n"
            + "    plans: list[Plan] = list(by_name.values())\n"
            + "    return [Booking(seats=plan.seats) for plan in plans]\n",
            id="comprehension-over-annotated-local",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: PositiveInt\n"
            + "@dataclass\nclass Booking:\n    seats: int\n"
            + "async def load() -> Plan:\n    return Plan(seats=1)\n"
            + "def grow(plan: Booking) -> None:\n    plan.seats += 1\n"
            + "async def book() -> Booking:\n    plan = await load()\n    return Booking(seats=plan.seats)\n",
            id="name-stored-only-in-another-scope",
        ),
        pytest.param(
            "from typing import Union\n"
            + _IMPORTS
            + "class Plan(BaseModel):\n    seats: Union[PositiveInt, None] = None\n"
            + "@dataclass\nclass Booking:\n    seats: int | None\n"
            + "def book(plan: Plan) -> Booking:\n    return Booking(seats=plan.seats)\n",
            id="typing-union-optional-bounded",
        ),
        pytest.param(
            "from typing import Union\n"
            + _IMPORTS
            + "class Plan(BaseModel):\n    seats: Union[Annotated[int, Field(ge=1)], None] = None\n"
            + "@dataclass\nclass Booking:\n    seats: int | None\n"
            + "def book(plan: Plan) -> Booking:\n    return Booking(seats=plan.seats)\n",
            id="typing-union-annotated-bounded",
        ),
    ],
)
def test_reports_erased_bound(tmp_path: Path, source: str) -> None:
    messages = _analyze(tmp_path, {"app/booking.py": source})
    assert len(messages) == 1
    assert "`Booking.seats` is a bare number" in messages[0]


def test_resolves_models_across_modules(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/plans.py": _IMPORTS + "class Plan(BaseModel):\n    seats: NonNegativeInt\n",
        "app/records.py": "from dataclasses import dataclass\n@dataclass\nclass Booking:\n    seats: int = 0\n",
        "app/service.py": (
            "from app.plans import Plan\nfrom app.records import Booking\n"
            "def book(plan: Plan) -> Booking:\n    return Booking(seats=plan.seats)\n"
        ),
    }
    messages = _analyze(tmp_path, files)
    assert len(messages) == 1
    assert "`Plan.seats`" in messages[0]


def test_resolves_imported_function_results(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/plans.py": _IMPORTS
        + "class Plan(BaseModel):\n    seats: NonNegativeInt\n"
        + "class Desk(BaseModel):\n    plan: Plan\n"
        + "async def load_desk() -> Desk:\n    return Desk(plan=Plan(seats=0))\n",
        "app/service.py": (
            "from dataclasses import dataclass\nfrom app.plans import load_desk\n"
            "@dataclass\nclass Booking:\n    seats: int\n"
            "async def book() -> Booking:\n    desk = await load_desk()\n    return Booking(seats=desk.plan.seats)\n"
        ),
    }
    messages = _analyze(tmp_path, files)
    assert len(messages) == 1
    assert "`Plan.seats`" in messages[0]


@pytest.mark.parametrize(
    "use",
    [
        pytest.param(
            "from app import plans\ndef book() -> Booking:\n    return Booking(seats=plans.load().seats)\n",
            id="module-attribute",
        ),
        pytest.param(
            "from app.plans import load_all\ndef book() -> Booking:\n    return Booking(seats=load_all()[0].seats)\n",
            id="subscript",
        ),
        pytest.param(
            "from app.plans import load_all\ndef book() -> list[Booking]:\n    return [Booking(seats=plan.seats) for plan in load_all()]\n",
            id="iteration",
        ),
        pytest.param(
            "from app.plans import by_name\ndef book() -> list[Booking]:\n"
            "    return [Booking(seats=plan.seats) for plan in by_name().values()]\n",
            id="mapping-values",
        ),
    ],
)
def test_resolves_imported_function_result_elements(tmp_path: Path, use: str) -> None:
    files = {
        "app/__init__.py": "",
        "app/plans.py": _IMPORTS
        + "class Plan(BaseModel):\n    seats: NonNegativeInt\n"
        + "def load() -> Plan:\n    return Plan(seats=0)\n"
        + "def load_all() -> list[Plan]:\n    return []\n"
        + "def by_name() -> dict[str, Plan]:\n    return {}\n",
        "app/service.py": "from dataclasses import dataclass\n@dataclass\nclass Booking:\n    seats: int\n" + use,
    }
    messages = _analyze(tmp_path, files)
    assert len(messages) == 1
    assert "`Plan.seats`" in messages[0]


def test_reports_len_count(tmp_path: Path) -> None:
    source = (
        _IMPORTS
        + "class FileSize(BaseModel):\n    byte_size: int\n    line_count: int\n"
        + "def measure(data: bytes, text: str) -> FileSize:\n"
        + "    return FileSize(byte_size=len(data), line_count=len(text.splitlines()))\n"
    )
    messages = _analyze(tmp_path, {"app/size.py": source})
    assert len(messages) == 2
    assert all("receives a `len()` count" in message for message in messages)


_HTTPX = "import httpx\n"


def test_reports_http_status(tmp_path: Path) -> None:
    source = (
        _IMPORTS
        + _HTTPX
        + "class PauseRejected(BaseModel):\n    ticket: str\n    status: int\n"
        + "@dataclass(frozen=True)\nclass CloseRejected:\n    status: int | None = None\n"
        + "async def pause(client: httpx.AsyncClient, ticket: str) -> PauseRejected:\n"
        + "    response = await client.post(ticket)\n"
        + "    return PauseRejected(ticket=ticket, status=int(response.status_code))\n"
        + "def rejected(exc: httpx.HTTPStatusError) -> PauseRejected:\n"
        + "    return PauseRejected(ticket='t', status=exc.response.status_code)\n"
        + "def close_failure(exc: Exception) -> CloseRejected:\n"
        + "    match exc:\n"
        + "        case ServiceError(status_code=status):\n            pass\n"
        + "        case httpx.HTTPStatusError(response=response):\n            status = response.status_code\n"
        + "        case _:\n            status = None\n"
        + "    return CloseRejected(status=status)\n"
        + "class ServiceError(Exception):\n    status_code: int\n"
    )
    messages = _analyze(tmp_path, {"app/pause.py": source})
    assert len(messages) == 3
    assert all("receives an HTTP `status_code`" in message for message in messages)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _IMPORTS
            + _HTTPX
            + "type HttpStatus = Annotated[int, Field(ge=100, le=599)]\n"
            + "class PauseRejected(BaseModel):\n    status: HttpStatus\n"
            + "def rejected(exc: httpx.HTTPStatusError) -> PauseRejected:\n"
            + "    return PauseRejected(status=exc.response.status_code)\n",
            id="bounded-target",
        ),
        pytest.param(
            _IMPORTS
            + _HTTPX
            + "class StatusClass(BaseModel):\n    hundreds: int\n"
            + "def status_class(response: httpx.Response) -> StatusClass:\n"
            + "    return StatusClass(hundreds=response.status_code // 100)\n",
            id="arithmetic-on-status",
        ),
        pytest.param(
            _IMPORTS
            + _HTTPX
            + "class PauseRejected(BaseModel):\n    status: int\n"
            + "def rejected(response: httpx.Response, fallback: int) -> PauseRejected:\n"
            + "    status = response.status_code\n    if status == 418:\n        status = fallback\n"
            + "    return PauseRejected(status=status)\n",
            id="local-also-assigned-other-value",
        ),
        pytest.param(
            _IMPORTS
            + "class PauseRejected(BaseModel):\n    status: int\n"
            + "def rejected(status: int) -> PauseRejected:\n    return PauseRejected(status=status)\n",
            id="parameter-not-status-read",
        ),
        pytest.param(
            _IMPORTS
            + _HTTPX
            + "class TransportFailed(Exception):\n    def __init__(self, status: int) -> None:\n        self.status = status\n"
            + "def failed(response: httpx.Response) -> TransportFailed:\n"
            + "    return TransportFailed(status=response.status_code)\n",
            id="plain-class-target",
        ),
    ],
)
def test_ignores_bounded_or_derived_http_status(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, {"app/pause.py": source}) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _IMPORTS
            + "class FileSize(BaseModel):\n    byte_size: NonNegativeInt\n"
            + "def measure(data: bytes) -> FileSize:\n    return FileSize(byte_size=len(data))\n",
            id="bounded-target",
        ),
        pytest.param(
            _IMPORTS
            + "@dataclass\nclass Skipped:\n    cases: int\n"
            + "def skipped(chosen: list[str], played: list[str]) -> Skipped:\n"
            + "    return Skipped(cases=len(chosen) - len(played))\n",
            id="difference-not-proven",
        ),
        pytest.param(
            _IMPORTS
            + "def len(value: object) -> int:\n    return -1\n"
            + "@dataclass\nclass Skipped:\n    cases: int\n"
            + "def skipped(chosen: list[str]) -> Skipped:\n    return Skipped(cases=len(chosen))\n",
            id="shadowed-len",
        ),
    ],
)
def test_ignores_unproven_or_bounded_len(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, {"app/size.py": source}) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: int\n"
            + "@dataclass\nclass Booking:\n    seats: int\n"
            + "def book(plan: Plan) -> Booking:\n    return Booking(seats=plan.seats)\n",
            id="unbounded-source",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: PositiveInt\n"
            + "@dataclass\nclass Booking:\n    seats: PositiveInt\n"
            + "def book(plan: Plan) -> Booking:\n    return Booking(seats=plan.seats)\n",
            id="bounded-target",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: PositiveInt\n"
            + "class Booking(BaseModel):\n    seats: int = Field(ge=1)\n"
            + "def book(plan: Plan) -> Booking:\n    return Booking(seats=plan.seats)\n",
            id="target-field-default-bound",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: PositiveInt\n"
            + "class Booking:\n    def __init__(self, seats: int) -> None:\n        self.seats = seats\n"
            + "def book(plan: Plan) -> Booking:\n    return Booking(seats=plan.seats)\n",
            id="plain-class-target",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: PositiveInt\n"
            + "@dataclass\nclass Booking:\n    seats: int\n"
            + "def book(plan) -> Booking:\n    return Booking(seats=plan.seats)\n",
            id="unannotated-receiver",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    label: str = Field(min_length=1)\n"
            + "@dataclass\nclass Booking:\n    label: str\n"
            + "def book(plan: Plan) -> Booking:\n    return Booking(label=plan.label)\n",
            id="string-bounds-out-of-scope",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: PositiveInt\n"
            + "@dataclass\nclass Booking:\n    seats: int\n"
            + "def book(plan: Plan) -> Booking:\n"
            + "    return Booking(seats=plan.seats)  # sarj-noqa: SARJ604\n",
            id="suppressed",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: PositiveInt\n"
            + "@dataclass\nclass Booking:\n    seats: int\n"
            + "async def load() -> Plan:\n    return Plan(seats=1)\n"
            + "async def book() -> Booking:\n    plan = await load()\n    plan.seats = 0\n"
            + "    return Booking(seats=plan.seats)\n",
            id="receiver-stored-in-same-scope",
        ),
        pytest.param(
            _IMPORTS
            + "class Plan(BaseModel):\n    seats: PositiveInt\n"
            + "@dataclass\nclass Booking:\n    seats: int\n"
            + "def book(raw: object) -> list[Booking]:\n    plans = raw\n"
            + "    return [Booking(seats=plan.seats) for plan in plans]\n",
            id="unannotated-local-container",
        ),
    ],
)
def test_ignores_kept_or_unproven_bounds(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, {"app/booking.py": source}) == []


def _messages(tmp_path: Path, files: dict[str, str], severity: Severity = Severity.WARNING) -> list[str]:
    paths: list[Path] = []
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        paths.append(path)
    diagnostics = analyze([NoErasedNumericBound.id], paths)
    assert all(diagnostic.severity is severity for diagnostic in diagnostics)
    return [diagnostic.message for diagnostic in diagnostics]


def test_model_validate_reports_an_inherited_bound_on_an_imported_model(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/experience.py": (
            "from typing import Annotated, ClassVar\nfrom pydantic import BaseModel, ConfigDict, Field\n"
            "type Rating = Annotated[int, Field(ge=1, le=5)]\n"
            "class Draft(BaseModel):\n"
            "    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra='forbid', strict=True)\n"
            "    rating: Rating\n"
            "class Experience(Draft):\n    purpose: str\n"
            "class Analysis(BaseModel):\n    experience: Experience | None\n"
        ),
        "app/public.py": (
            "from pydantic import BaseModel, ConfigDict, Field\nfrom app.experience import Analysis\n"
            "class PublicExperience(BaseModel):\n    model_config = ConfigDict(extra='forbid')\n"
            "    rating: int = Field(description='Rating from 1 to 5')\n    purpose: str\n"
            "def from_analysis(analysis: Analysis) -> PublicExperience | None:\n"
            "    experience = analysis.experience\n"
            "    return None if experience is None else PublicExperience.model_validate(experience, from_attributes=True)\n"
        ),
    }
    [message] = _messages(tmp_path, files)
    assert "`PublicExperience.rating` is a bare number but receives the bounded `Experience.rating`" in message


_ATTRIBUTE_MODELS = (
    _IMPORTS + "class Plan(BaseModel):\n    seats: PositiveInt\nclass Booking(BaseModel):\n    seats: int\n"
)
_ATTRIBUTE_COPY = "def book(plan: Plan) -> Booking:\n    return Booking.model_validate(plan, from_attributes=True)\n"


def test_model_validate_respects_suppressions(tmp_path: Path) -> None:
    files = {
        "app/booking.py": _ATTRIBUTE_MODELS + _ATTRIBUTE_COPY.rstrip() + "  # sarj-noqa: SARJ604\n",
    }
    assert _messages(tmp_path, files) == []


@pytest.mark.parametrize(
    ("models", "copy"),
    [
        pytest.param(
            _ATTRIBUTE_MODELS, _ATTRIBUTE_COPY.replace("from_attributes=True", "from_attributes=False"), id="false"
        ),
        pytest.param(
            _ATTRIBUTE_MODELS, _ATTRIBUTE_COPY.replace("from_attributes=True", "**options"), id="dynamic-options"
        ),
        pytest.param(
            _ATTRIBUTE_MODELS,
            _ATTRIBUTE_COPY.replace("plan, from_attributes=True", "{'seats': plan.seats}, from_attributes=True"),
            id="dictionary",
        ),
        pytest.param(
            _ATTRIBUTE_MODELS, _ATTRIBUTE_COPY.replace("plan: Plan", "plan: Plan | object"), id="ambiguous-source"
        ),
        pytest.param(
            _ATTRIBUTE_MODELS, _ATTRIBUTE_COPY.replace("plan: Plan", "plan: dict[str, int]"), id="dictionary-parameter"
        ),
        pytest.param(
            _ATTRIBUTE_MODELS,
            _ATTRIBUTE_COPY.replace("    return", "    plan.seats = 0\n    return"),
            id="mutated-source",
        ),
        pytest.param(
            _ATTRIBUTE_MODELS,
            _ATTRIBUTE_COPY.replace("    return", "    plan: Plan = {'seats': 0}\n    return"),
            id="annotated-dictionary",
        ),
        pytest.param(_ATTRIBUTE_MODELS.replace("seats: int", "seats: float"), _ATTRIBUTE_COPY, id="different-kind"),
        pytest.param(_ATTRIBUTE_MODELS.replace("seats: int", "seats: PositiveInt"), _ATTRIBUTE_COPY, id="bound-kept"),
        pytest.param(_ATTRIBUTE_MODELS.replace("seats: int", "chairs: int"), _ATTRIBUTE_COPY, id="different-name"),
        pytest.param(
            _ATTRIBUTE_MODELS.replace("seats: int", "seats: int = Field(validation_alias='chairs')"),
            _ATTRIBUTE_COPY,
            id="field-alias",
        ),
        pytest.param(
            _ATTRIBUTE_MODELS.replace("seats: int", "seats: Annotated[int, Field(alias='chairs')]"),
            _ATTRIBUTE_COPY,
            id="annotated-alias",
        ),
        pytest.param(
            _ATTRIBUTE_MODELS.replace(
                "seats: int", "seats: int\n    model_config = ConfigDict(alias_generator=str.upper)"
            ),
            _ATTRIBUTE_COPY,
            id="alias-generator",
        ),
        pytest.param(
            _ATTRIBUTE_MODELS.replace(
                "seats: int",
                "seats: int\n    @classmethod\n    def model_validate(cls, source: object, *, from_attributes: bool):\n        return cls(seats=0)",
            ),
            _ATTRIBUTE_COPY,
            id="validation-override",
        ),
        pytest.param(
            _ATTRIBUTE_MODELS.replace(
                "seats: int",
                "seats: int\n    @field_validator('seats')\n    @classmethod\n    def change_seats(cls, seats: int) -> int:\n        return seats + 1",
            ),
            _ATTRIBUTE_COPY,
            id="custom-validator",
        ),
        pytest.param(
            _ATTRIBUTE_MODELS.replace("seats: PositiveInt", "seats: Annotated[int, Field(gt=0), AfterValidator(zero)]"),
            _ATTRIBUTE_COPY,
            id="annotated-validator",
        ),
        pytest.param(
            _ATTRIBUTE_MODELS + "Booking.model_validate = custom_validate\n", _ATTRIBUTE_COPY, id="patched-target"
        ),
    ],
)
def test_model_validate_ignores_unproven_attribute_copies(tmp_path: Path, models: str, copy: str) -> None:
    assert _messages(tmp_path, {"app/booking.py": models + copy}) == []


_POSITIONAL_RECORD = "@dataclass(frozen=True, slots=True)\nclass Read:\n    text: str\n    reached: int\n"
_POSITIONAL_CALL = "def read(text: str) -> Read:\n    return Read(text, len(text))\n"


def test_positional_len_reports_a_plain_dataclass_field(tmp_path: Path) -> None:
    [message] = _messages(tmp_path, {"app/reader.py": _IMPORTS + _POSITIONAL_RECORD + _POSITIONAL_CALL})
    assert "`Read.reached` is a bare number but receives a `len()` count" in message


@pytest.mark.parametrize(
    ("record", "call"),
    [
        pytest.param(_POSITIONAL_RECORD.replace("class Read:", "class Read(Base):"), _POSITIONAL_CALL, id="base"),
        pytest.param(
            _POSITIONAL_RECORD.replace("frozen=True", "frozen=True, init=False"), _POSITIONAL_CALL, id="init-false"
        ),
        pytest.param(
            _POSITIONAL_RECORD.replace("frozen=True", "frozen=True, kw_only=True"), _POSITIONAL_CALL, id="kw-only"
        ),
        pytest.param(
            _POSITIONAL_RECORD + "    def __init__(self, text: str, reached: int) -> None: ...\n",
            _POSITIONAL_CALL,
            id="custom-init",
        ),
        pytest.param(
            _POSITIONAL_RECORD.replace("text: str", "text: InitVar[str]"),
            _POSITIONAL_CALL,
            id="init-var",
        ),
        pytest.param(
            _POSITIONAL_RECORD.replace("text: str", "text: str = field(init=False)"), _POSITIONAL_CALL, id="field"
        ),
        pytest.param(
            _POSITIONAL_RECORD.replace("reached: int", "reached: NonNegativeInt"), _POSITIONAL_CALL, id="bounded"
        ),
        pytest.param(
            _POSITIONAL_RECORD, _POSITIONAL_CALL.replace("Read(text, len(text))", "Read(*pieces, len(text))"), id="star"
        ),
        pytest.param(
            _POSITIONAL_RECORD,
            _POSITIONAL_CALL.replace("Read(text, len(text))", "Read(text, len(text) - 1)"),
            id="arithmetic",
        ),
        pytest.param(
            _POSITIONAL_RECORD,
            "def len(text: str) -> int:\n    return -1\n" + _POSITIONAL_CALL,
            id="shadowed-len",
        ),
        pytest.param(
            _POSITIONAL_RECORD, "setattr(Read, '__init__', custom_init)\n" + _POSITIONAL_CALL, id="patched-init"
        ),
    ],
)
def test_positional_len_ignores_an_unproven_dataclass_slot(tmp_path: Path, record: str, call: str) -> None:
    imports = _IMPORTS.replace("from dataclasses import dataclass", "from dataclasses import InitVar, dataclass, field")
    assert _messages(tmp_path, {"app/reader.py": imports + record + call}) == []


_COPY_MODEL = (
    "from typing import ClassVar, Final\n"
    "from pydantic import BaseModel, ConfigDict, NonNegativeInt, field_validator\n"
    "_CONFIG: Final[ConfigDict] = ConfigDict(frozen=True, extra='forbid', strict=True)\n"
    "class Snapshot(BaseModel):\n"
    "    model_config: ClassVar[ConfigDict] = _CONFIG\n"
    "    count: int = 0\n"
    "    fingerprint: str | None = None\n"
)
_COPY_HELPER = (
    "def sanitize(value: str) -> Snapshot:\n"
    "    if value:\n"
    "        return Snapshot(fingerprint=value)\n"
    "    return Snapshot()\n"
)
_COPY_UPDATE = (
    "def snapshot(value: str, words: list[str]) -> Snapshot:\n"
    "    return sanitize(value).model_copy(update={'count': len(words), 'fingerprint': None})\n"
)


def test_model_copy_reports_a_bare_count_on_a_local_pydantic_model(tmp_path: Path) -> None:
    [message] = _messages(tmp_path, {"app/snapshot.py": _COPY_MODEL + _COPY_HELPER + _COPY_UPDATE})
    assert "`Snapshot.count` is a bare number but receives a `len()` count" in message


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_COPY_UPDATE.replace("'fingerprint': None", "'count': 0"), id="duplicate-keys"),
        pytest.param(_COPY_UPDATE.replace("'count':", "select_field():"), id="computed-key"),
        pytest.param(_COPY_UPDATE.replace("'fingerprint': None", "**overrides"), id="unpacking"),
        pytest.param(_COPY_UPDATE.replace("update={", "deep=True, update={"), id="extra-argument"),
        pytest.param(_COPY_UPDATE.replace("len(words)", "len(words) - 1"), id="arithmetic"),
        pytest.param(_COPY_UPDATE.replace("len(words)", "len(*words)"), id="starred-len"),
        pytest.param(_COPY_UPDATE.replace("    return", "    len = len_words\n    return"), id="shadowed-len"),
        pytest.param(_COPY_UPDATE.replace("'count':", "'other':"), id="unknown-field"),
        pytest.param(_COPY_UPDATE.replace("sanitize(value)", "value"), id="opaque-receiver"),
        pytest.param("sanitize = external_sanitizer\n" + _COPY_UPDATE, id="ambiguous-helper"),
    ],
)
def test_model_copy_ignores_an_unproven_count_update(tmp_path: Path, source: str) -> None:
    assert _messages(tmp_path, {"app/snapshot.py": _COPY_MODEL + _COPY_HELPER + source}) == []


@pytest.mark.parametrize(
    ("model", "helper"),
    [
        pytest.param(_COPY_MODEL.replace("count: int", "count: NonNegativeInt"), _COPY_HELPER, id="bounded"),
        pytest.param(_COPY_MODEL.replace("count: int", "count: float"), _COPY_HELPER, id="wrong-kind"),
        pytest.param(_COPY_MODEL.replace("(BaseModel)", "(SnapshotBase)"), _COPY_HELPER, id="indirect-base"),
        pytest.param(_COPY_MODEL.replace("(BaseModel)", ""), _COPY_HELPER, id="plain-class"),
        pytest.param(
            _COPY_MODEL + "    def model_copy(self, *, update):\n        return self\n", _COPY_HELPER, id="override"
        ),
        pytest.param(
            _COPY_MODEL + "    @field_validator('count')\n    def normalize(cls, value):\n        return value\n",
            _COPY_HELPER,
            id="custom-validation",
        ),
        pytest.param(_COPY_MODEL + "setattr(Snapshot, 'model_copy', custom_copy)\n", _COPY_HELPER, id="patched-copy"),
        pytest.param(_COPY_MODEL + "_CONFIG.update(strict=False)\n", _COPY_HELPER, id="shared-config-mutated"),
        pytest.param(_COPY_MODEL, _COPY_HELPER.replace(" -> Snapshot", ""), id="untyped-helper"),
        pytest.param(
            _COPY_MODEL, _COPY_HELPER.replace("return Snapshot()", "return AnotherModel()"), id="different-return"
        ),
    ],
)
def test_model_copy_ignores_an_unproven_target_model(tmp_path: Path, model: str, helper: str) -> None:
    assert _messages(tmp_path, {"app/snapshot.py": model + helper + _COPY_UPDATE}) == []


_SHARE = "type Share = Annotated[float, Field(ge=0, le=1)]\n"


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _IMPORTS
            + _SHARE
            + "@dataclass(frozen=True)\nclass Tally:\n    share: float\n"
            + "class Report(BaseModel):\n    share: Share\n"
            + "def report(tally: Tally) -> Report:\n    return Report(share=tally.share)\n",
            id="dataclass-into-alias",
        ),
        pytest.param(
            _IMPORTS
            + "@dataclass(frozen=True)\nclass Tally:\n    share: float\n"
            + "class Report(BaseModel):\n    share: float = Field(ge=0, le=1)\n"
            + "def report(hits: int, total: int) -> Report:\n"
            + "    tally = Tally(share=hits / total)\n    return Report(share=tally.share)\n",
            id="local-constructor-into-field-default-bound",
        ),
        pytest.param(
            _IMPORTS
            + "class Batch(NamedTuple):\n    settled: int\n"
            + "@dataclass(frozen=True)\nclass Settlement:\n    settled: NonNegativeInt\n"
            + "def settle(batches: list[Batch]) -> list[Settlement]:\n"
            + "    return [Settlement(settled=batch.settled) for batch in batches]\n",
            id="named-tuple-elements-into-dataclass",
        ),
        pytest.param(
            _IMPORTS
            + "from typing import NewType\nSlotId = NewType('SlotId', int)\n"
            + "@dataclass(frozen=True)\nclass Route:\n    slot: SlotId\n"
            + "class Entry(BaseModel):\n    slot: NonNegativeInt\n"
            + "def entry(route: Route) -> Entry:\n    return Entry(slot=route.slot)\n",
            id="new-type-over-int-into-bounded",
        ),
        pytest.param(
            _IMPORTS
            + _SHARE
            + "@dataclass(frozen=True)\nclass Tally:\n    share: float\n    total: float\n"
            + "class Report(BaseModel):\n    share: Share\n"
            + "def report(tally: Tally) -> Report:\n"
            + "    if tally.total < 0 or tally.share == 1:\n        raise ValueError\n"
            + "    return Report(share=tally.share)\n",
            id="guard-on-another-field",
        ),
    ],
)
def test_reports_bare_source_of_bounded_field(tmp_path: Path, source: str) -> None:
    messages = _messages(tmp_path, {"app/report.py": source}, Severity.ERROR)
    assert len(messages) == 1
    assert "is a bare number but is copied into the bounded" in messages[0]


def test_reports_new_type_target_of_bounded_source_across_modules(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/ids.py": "from typing import NewType\nSlotId = NewType('SlotId', int)\n",
        "app/entry.py": (
            _IMPORTS
            + "from app.ids import SlotId\n"
            + "class Entry(BaseModel):\n    slot: NonNegativeInt\n"
            + "@dataclass(frozen=True)\nclass Route:\n    slot: SlotId | None\n"
            + "def route(entry: Entry) -> Route:\n    return Route(slot=entry.slot)\n"
        ),
    }
    messages = _messages(tmp_path, files, Severity.ERROR)
    assert len(messages) == 1
    assert "`Route.slot` is a bare number but receives the bounded `Entry.slot`" in messages[0]


def test_reports_bare_source_across_modules(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/tally.py": "from dataclasses import dataclass\n@dataclass(frozen=True)\nclass Tally:\n    share: float\n",
        "app/report.py": (
            _IMPORTS
            + "from pydantic import NonNegativeFloat\nfrom app.tally import Tally\n"
            + "class Report(BaseModel):\n    share: NonNegativeFloat = Field(le=1)\n"
            + "def report(tally: Tally) -> Report:\n    return Report(share=tally.share)\n"
        ),
    }
    messages = _messages(tmp_path, files, Severity.ERROR)
    assert len(messages) == 1
    assert "`Tally.share`" in messages[0]
    assert "`Report.share`" in messages[0]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _IMPORTS
            + _SHARE
            + "@dataclass(frozen=True)\nclass Tally:\n    share: Share\n"
            + "class Report(BaseModel):\n    share: Share\n"
            + "def report(tally: Tally) -> Report:\n    return Report(share=tally.share)\n",
            id="shared-alias",
        ),
        pytest.param(
            _IMPORTS
            + _SHARE
            + "from vendor.usage import Usage\n"
            + "class Report(BaseModel):\n    share: Share\n"
            + "def report(usage: Usage) -> Report:\n    return Report(share=usage.share)\n",
            id="third-party-source",
        ),
        pytest.param(
            _IMPORTS
            + _SHARE
            + "class Meter:\n    share: float\n    def __init__(self) -> None:\n        self.share = 0.5\n"
            + "class Report(BaseModel):\n    share: Share\n"
            + "def report(meter: Meter) -> Report:\n    return Report(share=meter.share)\n",
            id="plain-class-source",
        ),
        pytest.param(
            _IMPORTS
            + _SHARE
            + "@dataclass(frozen=True)\nclass Tally:\n    share: float\n"
            + "class Report(BaseModel):\n    share: Share\n"
            + "def report(tally: Tally) -> Report:\n    return Report(share=min(tally.share, 1.0))\n",
            id="transformed-value",
        ),
        pytest.param(
            _IMPORTS
            + _SHARE
            + "@dataclass(frozen=True)\nclass Tally:\n    share: float\n"
            + "class Report(BaseModel):\n    share: Share\n"
            + "def report(tally) -> Report:\n    return Report(share=tally.share)\n",
            id="unannotated-receiver",
        ),
        pytest.param(
            _IMPORTS
            + "Count = Annotated[int, Field(ge=0)]\n"
            + "from typing import NewType\nSlotId = NewType('SlotId', Count)\n"
            + "@dataclass(frozen=True)\nclass Route:\n    slot: SlotId\n"
            + "class Entry(BaseModel):\n    slot: NonNegativeInt\n"
            + "def entry(route: Route) -> Entry:\n    return Entry(slot=route.slot)\n",
            id="new-type-over-bounded-alias",
        ),
        pytest.param(
            _IMPORTS
            + "class Batch(NamedTuple):\n    settled: int\n"
            + "@dataclass(frozen=True)\nclass Settlement:\n    settled: PositiveInt\n"
            + "def settle(batches: list[Batch], plan: list[str]) -> list[Settlement]:\n"
            + "    return [Settlement(settled=batch.settled) for batch in batches if 1 <= batch.settled <= len(plan)]\n",
            id="comprehension-range-filter",
        ),
        pytest.param(
            _IMPORTS
            + _SHARE
            + "@dataclass(frozen=True)\nclass Tally:\n    share: float\n"
            + "class Report(BaseModel):\n    share: Share\n"
            + "def report(tally: Tally) -> Report:\n"
            + "    if tally.share < 0 or tally.share > 1:\n        raise ValueError\n"
            + "    return Report(share=tally.share)\n",
            id="early-raise",
        ),
        pytest.param(
            _IMPORTS
            + _SHARE
            + "@dataclass(frozen=True)\nclass Tally:\n    share: float\n"
            + "class Report(BaseModel):\n    share: Share\n"
            + "def report(tally: Tally) -> Report | None:\n"
            + "    if 0 <= tally.share <= 1:\n        return Report(share=tally.share)\n    return None\n",
            id="dominating-if",
        ),
    ],
)
def test_ignores_backed_or_unresolved_sources(tmp_path: Path, source: str) -> None:
    assert _messages(tmp_path, {"app/report.py": source}) == []


_EDITION = "class Edition(BaseModel):\n    number: Annotated[int, Field(ge=1)]\n    previous_number: int | None\n"
_EDITION_SQL = (
    'HISTORY = "SELECT e.number, prior.number AS previous_number FROM edition e LEFT JOIN edition prior ON true"\n'
)


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        pytest.param((_IMPORTS, _EDITION, _EDITION_SQL), ["Edition.previous_number"], id="same-model-join"),
        pytest.param(
            (
                _IMPORTS,
                "from psycopg.sql import SQL\n",
                "class Tier(BaseModel):\n    rank: PositiveInt\n",
                "@dataclass(frozen=True)\nclass Promotion:\n    top_rank: int\n    floor_rank: float | None\n",
                'PROMOTE = SQL(\'UPDATE tier SET rank = rank + 1 RETURNING "tier"."rank" AS "top_rank"\')\n',
                'FLOOR = """\n    SELECT low.rank AS floor_rank\n    FROM tier low\n"""\n',
            ),
            ["Promotion.top_rank", "Promotion.floor_rank"],
            id="returning-quoted-and-other-model",
        ),
    ],
)
def test_reports_bare_projection_of_bounded_column(tmp_path: Path, parts: tuple[str, ...], expected: list[str]) -> None:
    messages = _messages(tmp_path, {"app/editions.py": "".join(parts)}, Severity.ERROR)
    assert sorted(message.split("`")[1] for message in messages) == sorted(expected)


@pytest.mark.parametrize(
    "parts",
    [
        pytest.param(
            (
                _IMPORTS,
                _EDITION.replace("previous_number: int | None", "previous_number: PositiveInt | None"),
                _EDITION_SQL,
            ),
            id="alias-bounded",
        ),
        pytest.param(
            (_IMPORTS, _EDITION, "class Retry(BaseModel):\n    number: int\n", _EDITION_SQL),
            id="column-also-bare-in-module",
        ),
        pytest.param(
            (_IMPORTS, _EDITION.replace("Annotated[int, Field(ge=1)]", "int"), _EDITION_SQL),
            id="column-unbounded",
        ),
        pytest.param(
            (_IMPORTS, _EDITION, 'NOTE = "Show prior.number as previous_number in the header"\n'),
            id="not-a-query",
        ),
        pytest.param(
            (_IMPORTS, _EDITION, 'LATEST = "SELECT e.number AS number FROM edition e"\n'),
            id="unrenamed-column",
        ),
        pytest.param(
            (
                _IMPORTS,
                "class Edition(BaseModel):\n    number: PositiveInt\n",
                "class Row:\n    previous_number: int\n",
                _EDITION_SQL,
            ),
            id="plain-class-target",
        ),
    ],
)
def test_ignores_unproven_projections(tmp_path: Path, parts: tuple[str, ...]) -> None:
    assert _messages(tmp_path, {"app/editions.py": "".join(parts)}) == []


_ACTIVITY = (
    "class Activity(BaseModel):\n"
    "    phone: str\n"
    "    inbound: int\n"
    "    total: int | None\n"
    "    reviewed: NonNegativeInt\n"
)


def _source(*parts: str) -> str:
    return "".join(parts)


_SUMMARY_SQL = 'Q = "SELECT COUNT(*) AS total FROM calls"\n'
_ACTIVITY_SQL = '''ACTIVITY = """
SELECT phone,
       countIf(direction = 'inbound') AS inbound,
       COUNT(*)::bigint AS total,
       COUNT(*) FILTER (WHERE reviewed) AS reviewed
FROM calls GROUP BY phone
"""
'''


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        pytest.param((_IMPORTS, _ACTIVITY, _ACTIVITY_SQL), ["Activity.inbound", "Activity.total"], id="count-cast"),
        pytest.param(
            (
                _IMPORTS,
                "@dataclass(frozen=True)\nclass Tally:\n    seen: int\n",
                'TALLY = "SELECT DISTINCT uniqExact(caller) AS seen FROM calls"\n',
            ),
            ["Tally.seen"],
            id="distinct-uniq-dataclass",
        ),
    ],
)
def test_warns_on_bare_count_projection(tmp_path: Path, parts: tuple[str, ...], expected: list[str]) -> None:
    messages = _messages(tmp_path, {"app/activity.py": "".join(parts)})
    assert sorted(message.split("`")[1] for message in messages) == sorted(expected)
    assert all("`NonNegativeInt`" in message for message in messages)


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param('Q = "SELECT COUNT(*) - 1 AS total FROM calls"\n', id="arithmetic-after"),
        pytest.param('Q = "SELECT seats - COUNT(*) AS total FROM calls"\n', id="arithmetic-before"),
        pytest.param('Q = "SELECT GREATEST(0, COUNT(*)) AS total FROM calls"\n', id="wrapped"),
        pytest.param('Q = "SELECT COUNT(*) OVER (PARTITION BY phone) AS total FROM calls"\n', id="window"),
        pytest.param(
            'Q = "SELECT COUNT(*) AS total FROM calls"\nR = "SELECT SUM(delta) AS total FROM moves"\n',
            id="alias-also-from-other-expression",
        ),
        pytest.param('Q = "Show COUNT(*) AS total in the header"\n', id="not-a-query"),
        pytest.param('Q = "SELECT (SELECT COUNT(*) FROM calls) AS total"\n', id="scalar-subquery"),
    ],
)
def test_ignores_unproven_count_projection(tmp_path: Path, sql: str) -> None:
    source = _source(_IMPORTS, "class Summary(BaseModel):\n    total: int\n    ratio: float\n", sql)
    assert _messages(tmp_path, {"app/summary.py": source}) == []


def test_ignores_count_projection_into_bounded_float_or_plain_class(tmp_path: Path) -> None:
    source = _source(
        _IMPORTS,
        "class Summary(BaseModel):\n    total: PositiveInt\n    share: float\n",
        "class Row:\n    rows: int\n",
        'Q = "SELECT COUNT(*) AS total, COUNT(*) AS share, COUNT(*) AS rows FROM calls"\n',
    )
    assert _messages(tmp_path, {"app/summary.py": source}) == []


def test_count_projection_respects_suppressions(tmp_path: Path) -> None:
    source = _source(
        _IMPORTS,
        "class Summary(BaseModel):\n    total: int  # sarj-noqa: SARJ604 -- reconciled elsewhere\n",
        _SUMMARY_SQL,
    )
    assert _messages(tmp_path, {"app/summary.py": source}) == []


def test_count_projection_ignores_tests(tmp_path: Path) -> None:
    source = _source(_IMPORTS, "class Summary(BaseModel):\n    total: int\n", _SUMMARY_SQL)
    assert _messages(tmp_path, {"tests/test_summary.py": source}) == []
