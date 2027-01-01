from collections.abc import Mapping
from dataclasses import KW_ONLY, dataclass
import re
from typing import TYPE_CHECKING, ClassVar, Final, final, override

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from sarj_standards.libs.linting.text_paths import is_openapi_json_name
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path


_EXAMPLE_PATH: Final = "openapi.json"
_METHODS: Final = frozenset({"delete", "get", "head", "options", "patch", "post", "put", "trace"})
_DEFAULT_ID = """\
{
  "openapi": "3.1.0",
  "paths": {
    "/v1/orders/{order_id}": {
      "get": { "operationId": "get_order_v1_orders__order_id__get", "responses": {} }
    }
  }
}
"""


class _OpenApiDocument(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")

    openapi: str
    paths: Mapping[str, JsonValue]


@dataclass(frozen=True, slots=True)
class _Operation:
    operation_id: str
    _: KW_ONLY
    url: str
    method: str

    @property
    def carries_url(self) -> bool:
        suffix = re.sub(r"\W", "_", f"{self.url}_{self.method}")
        return len(self.operation_id) > len(suffix) and self.operation_id.endswith(suffix)


@final
class OpenapiOperationIdCarriesUrl(Rule):
    id = "openapi-operation-id-carries-url"
    documentation = RuleMeta(
        code="SARJ351",
        default_level=DefaultLevel.WARNING,
        summary="Name OpenAPI operations after the handler, without its URL.",
        rationale=(
            "FastAPI's default operation ID joins the handler name, the whole path and the method. Generated clients "
            "name their functions and types after it, so callers read `get_order_v1_orders__order_id__get`, and a "
            "new path prefix or parameter name renames code in every client."
        ),
        remediation=(
            "Pass `generate_unique_id_function` to `FastAPI` and return the handler name, with the router's tag in "
            "front if two handlers share a name. Then generate the OpenAPI file and its clients again. Callers of a "
            "published client have to change their names once."
        ),
        category=RuleCategory.MAINTAINABILITY,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/*openapi*.json",),
        references=(
            "https://fastapi.tiangolo.com/advanced/generate-clients/#custom-generate-unique-id-function",
            "https://fastapi.tiangolo.com/advanced/path-operation-advanced-configuration/",
        ),
        examples={
            "default-operation-id": RuleExample(
                title="The default ID repeats the path and the method",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _DEFAULT_ID},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "handler-operation-id": RuleExample(
                title="The ID is the handler name and stays the same when the path changes",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _DEFAULT_ID.replace("get_order_v1_orders__order_id__get", "get_order")},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            "Reads JSON files whose name contains `openapi` and that have a top-level `openapi` version.",
            (
                "Reports a file once, at its first such ID, when most of its IDs end with their own complete path and "
                "method in FastAPI's spelling. A few handwritten IDs that end this way are accepted."
            ),
            "Cannot see whether a client is published, so there is no automatic fix.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if not is_openapi_json_name(path.name) or '"operationId"' not in source:
            return []
        try:
            document = _OpenApiDocument.model_validate_json(source)
        except ValidationError:
            return []
        operations = [
            _Operation(operation_id, url=url, method=method)
            for url, item in document.paths.items()
            if isinstance(item, dict)
            for method, operation in item.items()
            if method in _METHODS
            and isinstance(operation, dict)
            and isinstance(operation_id := operation.get("operationId"), str)
        ]
        default_ids = [operation.operation_id for operation in operations if operation.carries_url]
        if len(default_ids) * 2 <= len(operations):
            return []
        first = re.search(rf'"operationId"\s*:\s*"{re.escape(default_ids[0])}"', source)
        return [
            Finding(
                path,
                1 if first is None else source.count("\n", 0, first.start()) + 1,
                self.documentation.code,
                f"Operation IDs such as `{default_ids[0]}` repeat the URL and method, so generated clients do too. "
                "Pass `generate_unique_id_function` to `FastAPI`, return the handler name, then generate this file "
                "again.",
            )
        ]
