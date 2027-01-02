from collections.abc import Mapping
import re
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError


class _Components(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")

    schemas: Mapping[str, JsonValue] = Field(default_factory=dict)


class _OpenApiDocument(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")

    openapi: str
    components: _Components = Field(default_factory=_Components)


def openapi_schema_names(source: str) -> tuple[str, ...]:
    try:
        document = _OpenApiDocument.model_validate_json(source)
    except ValidationError:
        return ()
    return tuple(document.components.schemas)


def json_key_line(source: str, *, key: str) -> int:
    match = re.search(rf'"{re.escape(key)}"\s*:', source)
    return 1 if match is None else source.count("\n", 0, match.start()) + 1
