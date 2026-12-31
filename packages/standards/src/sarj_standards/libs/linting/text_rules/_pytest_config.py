from collections.abc import Mapping
from configparser import ConfigParser
import tomllib
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, JsonValue

from sarj_standards.libs.linting.read_tracking import record_read


if TYPE_CHECKING:
    from pathlib import Path


class _Tools(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")
    pytest: Mapping[str, JsonValue] | None = None


class _Pyproject(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")
    tool: _Tools | None = None


def read_text(path: Path) -> str | None:
    record_read(path)
    try:
        return path.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return None


def pyproject_table(source: str) -> dict[str, JsonValue] | None:
    project = _Pyproject.model_validate(tomllib.loads(source))
    return None if project.tool is None or project.tool.pytest is None else dict(project.tool.pytest)


def ini_section(name: str, source: str) -> dict[str, str] | None:
    parser = ConfigParser(interpolation=None)
    parser.read_string(source)
    section = "tool:pytest" if name == "setup.cfg" else "pytest"
    return dict(parser.items(section)) if parser.has_section(section) else None
