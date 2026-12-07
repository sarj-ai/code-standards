from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_nullable_collaborator import NoNullableCollaborator


def test_documented_examples() -> None:
    verify_native_rule(NoNullableCollaborator, analyze)


_TYPES = (
    "from abc import ABC, abstractmethod\nfrom dataclasses import dataclass\nfrom enum import StrEnum\n"
    "from pydantic import BaseModel\n\n"
    "class Canary(ABC):\n    @abstractmethod\n    async def run(self) -> None: ...\n\n"
    "class CanaryService(Canary):\n    async def run(self) -> None: ...\n\n"
    "class Settings(BaseModel):\n    def url(self) -> str: ...\n\n"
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
        "from typing import Optional\nfrom app.types import Canary, CanaryService, Holder, Mode, Settings, Window\n\n"
        f"def build({signature}) -> None: ...\n"
    )
    return [diagnostic.message for diagnostic in analyze([NoNullableCollaborator.id], [target, package / "types.py"])]


@pytest.mark.parametrize(
    ("signature", "count"),
    [
        ("service: Canary | None = None", 1),
        ("service: None | CanaryService", 1),
        ("service: Optional[CanaryService]", 1),
        ("service: CanaryService", 0),
        ("settings: Settings | None", 0),
        ("window: Window | None", 0),
        ("mode: Mode | None", 0),
        ("holder: Holder | None", 0),
        ("name: str | None", 0),
    ],
)
def test_nullable_collaborators(tmp_path: Path, signature: str, count: int) -> None:
    assert len(_check(tmp_path, signature)) == count
