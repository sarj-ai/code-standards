from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_dict_literal_from_dict import NoDictLiteralFromDict


_CALL = 'Body.from_dict({"name": name})'


def test_documented_examples() -> None:
    verify_native_rule(NoDictLiteralFromDict, analyze)


@pytest.mark.parametrize(
    "source",
    [
        "Body.from_dict(payload)",
        'Body.from_dict({**base, "name": name})',
        "Body.from_dict({})",
        'Body.model_validate({"name": name})',
    ],
)
def test_ignores_near_misses(source: str) -> None:
    assert NoDictLiteralFromDict().check(Path("case.py"), source) == []


def test_reports_at_call() -> None:
    (finding,) = NoDictLiteralFromDict().check(Path("case.py"), f"body = {_CALL}\n")
    assert (finding.line, finding.col) == (1, 8)
    assert finding.severity is Severity.ERROR


def test_skips_test_file() -> None:
    assert NoDictLiteralFromDict().check(Path("tests/test_body.py"), f"body = {_CALL}\n") == []


def test_skips_generated_file() -> None:
    assert NoDictLiteralFromDict().check(Path("case.py"), f"# @generated\n{_CALL}\n") == []


def test_honours_suppression() -> None:
    source = f"{_CALL}  # sarj-noqa: {NoDictLiteralFromDict.code}\n"
    assert NoDictLiteralFromDict().check(Path("case.py"), source) == []


_STRICT = "from pydantic import BaseModel, ConfigDict\nclass Summary(BaseModel):\n    model_config = ConfigDict(strict=True)\n    duration: int\n"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("Summary.model_validate({'duration': row.total_duration})", 1),
        ("Summary.model_validate({'duration': 2})", 1),
        ("Summary(duration=row.total_duration)", 0),
        ("Summary.model_validate(row, from_attributes=True)", 0),
        ("Summary.model_validate({'duration': row.total_duration}, context=ctx)", 0),
        ("Summary.model_validate({'duration': row.total_duration}, strict=False)", 0),
        ("Summary.model_validate({'wire_duration': row.total_duration})", 0),
        ("Summary.model_validate({**data, 'duration': 1})", 0),
        ("Summary.model_validate({key: 1})", 0),
        ("Summary.model_validate({})", 0),
        ("Summary.model_validate(data)", 0),
    ],
)
def test_strict_model_literals_and_boundary_near_misses(body: str, expected: int) -> None:
    assert len(NoDictLiteralFromDict().check(Path("app/model.py"), _STRICT + body + "\n")) == expected


def test_same_object_advice_retains_renamed_attribute() -> None:
    (finding,) = NoDictLiteralFromDict().check(
        Path("app/model.py"), _STRICT + "Summary.model_validate({'duration': row.total_duration})\n"
    )
    assert "model_validate(row, from_attributes=True)" in finding.message
    assert "validation aliases" in finding.message
    assert not finding.fixes


@pytest.mark.parametrize(
    "model",
    [
        _STRICT.replace("strict=True", "strict=False"),
        _STRICT.replace("strict=True", "strict=setting"),
        _STRICT.replace("ConfigDict(strict=True)", "ConfigDict(**settings)"),
        _STRICT.replace("ConfigDict(strict=True)", "{'strict': False}"),
        "class Summary:\n    model_config = {'strict': True}\n    duration: int\n",
        _STRICT + "    @classmethod\n    def model_validate(cls, value):\n        return cls()\n",
    ],
    ids=["coercing", "dynamic", "spread-config", "non-strict-dict", "plain-class", "override"],
)
def test_preserves_coercing_unresolved_and_overridden_validation(model: str) -> None:
    assert (
        NoDictLiteralFromDict().check(Path("app/model.py"), model + "Summary.model_validate({'duration': '2'})\n") == []
    )


def test_imported_model_uses_project_ancestry(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='fixture'\nversion='0.1.0'\n")
    (tmp_path / "app").mkdir()
    (tmp_path / "app/__init__.py").write_text("")
    (tmp_path / "app/models.py").write_text(_STRICT)
    source = tmp_path / "app/use.py"
    source.write_text(
        "from app.models import Summary as Output\nOutput.model_validate({'duration': row.total_duration})\n"
    )
    (finding,) = analyze([NoDictLiteralFromDict.id], [source])
    assert finding.code == "SARJ633"


def test_history_summary_before_and_after() -> None:
    model = "from datetime import datetime\nfrom pydantic import BaseModel, ConfigDict, Field, NonNegativeInt\nclass _Summary(BaseModel):\n    model_config = ConfigDict(frozen=True, extra='forbid', strict=True)\n    id: CallId\n    status: CallStatus\n    direction: PhoneDirection | None\n    created_at: datetime\n    started_at: datetime | None\n    ended_at: datetime\n    duration: int | None\n"
    before = "def _summary(row: LightCallRow) -> _Summary:\n    return _Summary.model_validate({'id': row.id, 'status': row.status, 'direction': row.direction, 'created_at': row.created_at, 'started_at': row.started_at, 'ended_at': row.ended_at, 'duration': row.total_duration})\n"
    after_model = model.replace(
        "duration: int | None", "duration: NonNegativeInt | None = Field(validation_alias='total_duration')"
    )
    after = (
        "def _summary(row: LightCallRow) -> _Summary:\n    return _Summary.model_validate(row, from_attributes=True)\n"
    )
    assert len(NoDictLiteralFromDict().check(Path("app/history.py"), model + before)) == 1
    assert NoDictLiteralFromDict().check(Path("app/history.py"), after_model + after) == []


@pytest.mark.parametrize(
    "field",
    [
        "duration: Annotated[int, BeforeValidator(int)]",
        "duration: Annotated[int, PlainValidator(int)]",
        "duration: Annotated[int, WrapValidator(parse)]",
        "duration: int = Field(strict=False)",
        "duration: Annotated[int, Field(strict=False)]",
    ],
)
def test_preserves_strict_models_with_input_conversions(field: str) -> None:
    source = (
        "from typing import Annotated\nfrom pydantic import BeforeValidator, PlainValidator, WrapValidator, Field\n"
        + _STRICT.replace("duration: int", field)
        + "Summary.model_validate({'duration': wire_value})\n"
    )
    assert NoDictLiteralFromDict().check(Path("app/model.py"), source) == []


def test_imported_validator_alias_keeps_the_boundary(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='fixture'\nversion='0.1.0'\n")
    (tmp_path / "app").mkdir()
    (tmp_path / "app/__init__.py").write_text("")
    (tmp_path / "app/domains.py").write_text(
        "from typing import Annotated\nfrom pydantic import PlainValidator\nSeconds = Annotated[int, PlainValidator(int)]\n"
    )
    source = tmp_path / "app/models.py"
    source.write_text(
        "from app.domains import Seconds\n"
        + _STRICT.replace("duration: int", "duration: Seconds")
        + "Summary.model_validate({'duration': wire_value})\n"
    )
    assert analyze([NoDictLiteralFromDict.id], [source]) == []


@pytest.mark.parametrize(
    "model",
    [
        _STRICT.replace("ConfigDict(strict=True)", "{'strict': True, 'strict': False}"),
        _STRICT + "    def __init__(self, **data):\n        super().__init__(**data)\n",
        "from pydantic import model_validator\n"
        + _STRICT
        + "    @model_validator(mode='before')\n    @classmethod\n    def parse(cls, value):\n        return value\n",
    ],
    ids=["last-config-wins", "custom-init", "model-validator"],
)
def test_preserves_constructor_and_validator_protocols(model: str) -> None:
    assert (
        NoDictLiteralFromDict().check(
            Path("app/model.py"), model + "Summary.model_validate({'duration': wire_value})\n"
        )
        == []
    )


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        (
            """from typing import ClassVar
from pydantic import BaseModel, ConfigDict
class Summary(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra='forbid', strict=True)
    duration: int
""",
            1,
        ),
        (
            """from typing import ClassVar
from pydantic import BaseModel, ConfigDict
class Summary(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra='forbid', strict=False)
    duration: int
""",
            0,
        ),
        (
            """from typing import ClassVar
from pydantic import BaseModel, ConfigDict
class _StrictBase(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra='forbid', strict=True)
class Summary(_StrictBase):
    duration: int
""",
            1,
        ),
        (
            """from typing import ClassVar
from pydantic import BaseModel, ConfigDict
class _StrictBase(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)
class Summary(_StrictBase):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)
    duration: int
""",
            1,
        ),
        (
            """from typing import ClassVar
from pydantic import BaseModel, ConfigDict
class _StrictBase(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)
class Summary(_StrictBase):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=False)
    duration: int
""",
            0,
        ),
        (
            """from typing import ClassVar
from pydantic import BaseModel, ConfigDict
class _StrictBase(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)
class Summary(_StrictBase):
    model_config = ConfigDict(**settings)
    duration: int
""",
            0,
        ),
        (
            """from typing import ClassVar
from pydantic import BaseModel, ConfigDict
class _LooseBase(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=False)
class _StrictBase(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)
class Summary(_LooseBase, _StrictBase):
    duration: int
""",
            0,
        ),
    ],
    ids=[
        "annotated-strict",
        "annotated-non-strict",
        "inherited-strict",
        "inherited-strict-with-child-frozen",
        "child-overrides-strict-false",
        "child-spread-config-abstains",
        "mro-first-base-strict-false-wins",
    ],
)
def test_annotated_and_inherited_strict_model_config(model: str, expected: int) -> None:
    assert (
        len(NoDictLiteralFromDict().check(Path("app/model.py"), model + "Summary.model_validate({'duration': 2})\n"))
        == expected
    )


@pytest.mark.parametrize(
    "source",
    [
        """from typing import ClassVar
from pydantic import BaseModel, ConfigDict, Json
class Payload(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)
    body: Json[dict[str, int]]
Payload.model_validate({'body': response.content})
""",
        """from typing import ClassVar
from pydantic import BaseModel, ConfigDict, ValidationError
class Summary(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)
    duration: int
try:
    Summary.model_validate({'duration': raw})
except ValidationError:
    pass
""",
        """from typing import ClassVar
from pydantic import BaseModel, ConfigDict
class Summary(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)
    duration: int
Summary.model_validate({'duration': payload.get('duration')})
""",
    ],
    ids=["pydantic-json-field", "explicit-validation-error-boundary", "mapping-get-wire-lookup"],
)
def test_preserves_wire_validation_boundaries(source: str) -> None:
    assert NoDictLiteralFromDict().check(Path("app/model.py"), source) == []


_DISPATCH = (
    "from typing import Annotated, Literal\nfrom pydantic import BaseModel, ConfigDict, Discriminator, Field\n"
    "class Card(BaseModel):\n    model_config = ConfigDict(strict=True)\n    kind: Literal['card']\n"
    "class Wire(BaseModel):\n    model_config = ConfigDict(strict=True)\n    kind: Literal['wire']\n"
    "type Method = Annotated[Card | Wire, Discriminator('kind')]\n"
    "class Payment(BaseModel):\n    model_config = ConfigDict(strict=True)\n    total: int\n"
    "    method: Annotated[Card | Wire, Field(discriminator='kind')] | None\n    fallback: Method | None = None\n"
)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("Payment.model_validate({'total': 1, 'method': {'kind': row.kind}})", 0),
        ("Payment.model_validate({'total': 1, 'method': None if row.kind is None else fields})", 0),
        ("Payment.model_validate({'total': 1, 'fallback': fields})", 0),
        ("Payment.model_validate({'total': 1, 'method': None})", 1),
        ("Payment.model_validate({'total': 1, 'method': Card(kind='card')})", 1),
        ("Payment.model_validate({'total': 1})", 1),
    ],
    ids=(
        "tag-dict",
        "optional-tag-dict",
        "aliased-discriminator",
        "constant-variant",
        "constructed-variant",
        "no-union-key",
    ),
)
def test_skips_dicts_that_dispatch_a_discriminated_union(body: str, expected: int) -> None:
    assert len(NoDictLiteralFromDict().check(Path("app/model.py"), _DISPATCH + body + "\n")) == expected
