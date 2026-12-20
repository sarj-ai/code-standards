from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_nullable_collaborator import NoNullableCollaborator


def test_documented_examples() -> None:
    verify_native_rule(NoNullableCollaborator, analyze)


_TYPES = (
    "from abc import ABC, abstractmethod\nfrom dataclasses import dataclass\nfrom enum import StrEnum\n"
    "from attrs import define as _define\nfrom pydantic import BaseModel\n\n"
    "class Canary(ABC):\n    @abstractmethod\n    async def run(self) -> None: ...\n\n"
    "class CanaryService(Canary):\n    async def run(self) -> None: ...\n\n"
    "class Settings(BaseModel):\n    def url(self) -> str: ...\n\n"
    "class _Value(BaseModel): ...\n\n"
    "@_define\nclass Reply:\n    def to_dict(self) -> dict: ...\n\n"
    "class Definition(_Value):\n    def matches(self) -> bool: ...\n\n"
    "class Pending:\n    @staticmethod\n    def start() -> Pending | None: ...\n    async def take(self) -> bytes: ...\n\n"
    "@dataclass\nclass Window:\n    def contains(self) -> bool: ...\n\n"
    "class Mode(StrEnum):\n    ON = 'on'\n\n"
    "class Holder:\n    name: str\n"
)


def _check(tmp_path: Path, signature: str) -> list[str]:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\n")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "types.py").write_text(_TYPES)
    target = package / "factory.py"
    target.write_text(
        "from typing import Annotated, Literal, Optional, Union\n"
        "from app.types import Canary, CanaryService, Definition, Holder, Mode, Pending, Reply, Settings, Window\n\n"
        f"def build({signature}) -> None: ...\n"
    )
    findings = analyze([NoNullableCollaborator.id], [target, package / "types.py"])
    assert {finding.severity for finding in findings} <= {Severity.ERROR}
    return [finding.message for finding in findings]


@pytest.mark.parametrize(
    ("signature", "count"),
    [
        ("service: Canary | None = None", 1),
        ("service: None | CanaryService", 1),
        ("service: Optional[CanaryService]", 1),
        ("service: Union[CanaryService, None]", 1),
        ("service: Union[None, CanaryService]", 1),
        ("service: Union[CanaryService, Literal[Mode.ON]]", 1),
        ("service: Annotated[CanaryService | None, 'dep']", 1),
        ("service: Annotated[Optional[CanaryService], 'dep']", 1),
        ("service: CanaryService", 0),
        ("service: CanaryService | Literal[Mode.ON]", 1),
        ("service: Literal[Mode.ON] | Canary", 1),
        ("service: CanaryService | Literal['off']", 0),
        ("definition: Definition | None", 0),
        ("pending: Pending | None", 0),
        ("reply: Reply | None", 0),
        ("settings: Settings | None", 0),
        ("window: Window | None", 0),
        ("mode: Mode | None", 0),
        ("holder: Holder | None", 0),
        ("name: str | None", 0),
    ],
)
def test_nullable_collaborators(tmp_path: Path, signature: str, count: int) -> None:
    assert len(_check(tmp_path, signature)) == count


def test_names_the_sentinel(tmp_path: Path) -> None:
    assert (
        "accepts the sentinel `Mode.ON` for collaborator `Canary`"
        in _check(tmp_path, "service: Canary | Literal[Mode.ON]")[0]
    )


def test_skips_lazily_filled_constructor_parameters(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\n")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "types.py").write_text(_TYPES)
    target = package / "models.py"
    target.write_text(
        "from app.types import Canary\n\n"
        "class Models:\n"
        "    def __init__(self, canary: Canary | None = None, other: Canary | None = None) -> None:\n"
        "        self._canary = canary\n        self._other = other\n\n"
        "    def canary(self) -> Canary:\n        self._canary = self._canary or load()\n        return self._canary\n"
    )
    findings = analyze([NoNullableCollaborator.id], [target, package / "types.py"])
    assert [finding.message.split("`")[1] for finding in findings] == ["other"]


def test_skips_annotated_lazy_parameter_and_optional_self_factory(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\n")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "types.py").write_text(
        _TYPES
        + "\nfrom typing import Optional, Self\n\n"
        + "class OptionalFactory:\n"
        + "    @classmethod\n"
        + "    def try_open(cls) -> Optional[Self]: ...\n"
        + "    async def take(self) -> bytes: ...\n"
    )
    target = package / "models.py"
    target.write_text(
        "from app.types import Canary, OptionalFactory\n\n"
        "class Models:\n"
        "    def __init__(self, canary: Canary | None = None, factory: OptionalFactory | None = None) -> None:\n"
        "        self._canary: Canary | None = canary\n"
        "        self._factory = factory\n\n"
        "    def canary(self) -> Canary:\n"
        "        self._canary: Canary | None = self._canary or load()\n"
        "        return self._canary\n"
    )
    assert analyze([NoNullableCollaborator.id], [target, package / "types.py"]) == []
