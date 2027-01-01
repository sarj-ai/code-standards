from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze


if TYPE_CHECKING:
    from pathlib import Path


_HEADER = """\
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


"""
_SHARED = """\
class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


"""
_IMPOSSIBLE_BOUNDS = "class Page(_Record):\n    size: int = Field(gt=0, lt=1)\n"
_BOUNDS_RULE = "no-impossible-pydantic-field-bounds"


@pytest.mark.parametrize(
    ("rule", "model"),
    [
        pytest.param(_BOUNDS_RULE, _IMPOSSIBLE_BOUNDS, id="field-bounds"),
        pytest.param(
            "invalid-pydantic-field-default",
            "class Page(_Record):\n    size: Annotated[int, Field(gt=0)] = 0\n",
            id="field-default",
        ),
        pytest.param(
            "no-frozen-after-validator-field-write",
            (
                "class Page(_Record):\n    size: int\n\n"
                '    @model_validator(mode="after")\n    def fix(self) -> "Page":\n'
                "        self.size = 1\n        return self\n"
            ),
            id="frozen-setting-of-the-base",
        ),
        pytest.param(
            "no-unknown-pydantic-validator-field",
            (
                "class Page(_Record):\n    size: int\n\n"
                '    @field_validator("missing")\n    @classmethod\n'
                "    def check(cls, value: int) -> int:\n        return value\n"
            ),
            id="validator-field",
        ),
        pytest.param(
            "no-invalid-pydantic-bypass",
            'class Job(_Record):\n    kind: Literal["queued", "done"]\n\n\njob = Job.model_construct(kind="unknown")\n',
            id="bypass",
        ),
    ],
)
def test_rules_read_through_a_private_base_that_only_shares_config(tmp_path: Path, rule: str, model: str) -> None:
    module = tmp_path / "models.py"
    module.write_text(_HEADER + _SHARED + model, encoding="utf-8")

    assert len(analyze([rule], [module])) == 1


@pytest.mark.parametrize(
    "base",
    [
        pytest.param(_SHARED.replace("extra=", "use_enum_values=True, extra="), id="setting-that-changes-values"),
        pytest.param(_SHARED.replace("\n\n\n", "\n    total: int\n\n\n"), id="base-with-a-field"),
        pytest.param(_SHARED + "def _build(_Record: type) -> None: ...\n\n\n", id="name-bound-twice"),
        pytest.param(
            _SHARED + "try:\n    from legacy import _Record\nexcept ImportError:\n    pass\n\n\n",
            id="name-imported-again",
        ),
        pytest.param(_SHARED + "match object():\n    case _Record:\n        pass\n\n\n", id="name-captured-by-match"),
    ],
)
def test_other_bases_are_not_plain_models(tmp_path: Path, base: str) -> None:
    module = tmp_path / "models.py"
    module.write_text(_HEADER + base + _IMPOSSIBLE_BOUNDS, encoding="utf-8")

    assert analyze([_BOUNDS_RULE], [module]) == []


def test_settings_class_reads_the_flag_of_a_shared_base(tmp_path: Path) -> None:
    module = tmp_path / "settings.py"
    module.write_text(
        "from pydantic import BaseModel, ConfigDict, SecretStr\nfrom pydantic_settings import BaseSettings\n\n\n"
        "class _Hidden(BaseModel):\n    model_config = ConfigDict(hide_input_in_errors=True)\n\n\n"
        "class Settings(_Hidden, BaseSettings):\n    api_token: SecretStr\n",
        encoding="utf-8",
    )

    assert analyze(["require-hidden-settings-input"], [module]) == []
