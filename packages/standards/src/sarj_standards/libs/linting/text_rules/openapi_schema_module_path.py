from collections import defaultdict
from collections.abc import Mapping
import re
from typing import TYPE_CHECKING, ClassVar, Final, final, override

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from sarj_standards.libs.linting.text_paths import is_openapi_json_name
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path


_EXAMPLE_PATH: Final = "openapi.json"
_MODULE_QUALIFIED_RE: Final = re.compile(
    r"(?P<module>[a-z_]\w*?)__(?P<class_name>_*[A-Z]\w*)(?:-(?:Input|Output))?", re.ASCII
)
_SHARED_NAME = """\
{
  "openapi": "3.1.0",
  "components": {
    "schemas": {
      "shop__orders__Status": { "enum": ["open", "paid"], "type": "string" },
      "shop__refunds__Status": { "enum": ["asked", "sent"], "type": "string" }
    }
  }
}
"""
_OWN_NAMES = _SHARED_NAME.replace("shop__orders__", "Order").replace("shop__refunds__", "Refund")


class _Components(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")

    schemas: Mapping[str, JsonValue] = Field(default_factory=dict)


class _OpenApiDocument(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")

    openapi: str
    components: _Components = Field(default_factory=_Components)


@final
class OpenapiSchemaModulePath(Rule):
    id = "openapi-schema-module-path"
    documentation = RuleMeta(
        code="SARJ350",
        default_level=DefaultLevel.WARNING,
        summary="Give each Python class in an OpenAPI schema its own name.",
        rationale=(
            "When two classes in one API share a name, Pydantic tells them apart by putting the module path into both "
            "schema names. Generated clients take over those names. Adding the second class renames the first one's "
            "schema, and moving either class to another module renames it again, so client code breaks although the "
            "data stays the same."
        ),
        remediation=(
            "If the classes mean the same thing, keep one and import it. Otherwise name each after what it describes, "
            "such as `OrderStatus` and `RefundStatus`. Then generate the OpenAPI file and its clients again."
        ),
        category=RuleCategory.MAINTAINABILITY,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/*openapi*.json",),
        references=(
            "https://docs.pydantic.dev/latest/concepts/json_schema/",
            "https://fastapi.tiangolo.com/advanced/generate-clients/",
        ),
        examples={
            "shared-class-name": RuleExample(
                title="Two classes named `Status` put their module paths into the schema names",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _SHARED_NAME},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "own-class-names": RuleExample(
                title="Each class has its own name, so the schema names are short and stable",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _OWN_NAMES},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            "Reads JSON files whose name contains `openapi` and that have a top-level `openapi` version.",
            (
                "Reports a class name once per file, and only when the file holds it under two or more module paths. "
                "A generic class whose type arguments differ is not compared."
            ),
            "Cannot tell whether the classes mean the same thing, so there is no automatic fix.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if not is_openapi_json_name(path.name) or "__" not in source:
            return []
        try:
            document = _OpenApiDocument.model_validate_json(source)
        except ValidationError:
            return []
        schemas_by_class: defaultdict[str, dict[str, str]] = defaultdict(dict)
        for schema in document.components.schemas:
            if (match := _MODULE_QUALIFIED_RE.fullmatch(schema)) is not None:
                module = match["module"].replace("__", ".")
                schemas_by_class[match["class_name"]].setdefault(module, schema)
        return [
            Finding(
                path,
                _key_line(source, key=next(iter(schemas.values()))),
                self.documentation.code,
                f"Classes named `{class_name}` in {' and '.join(f'`{module}`' for module in schemas)} put their module "
                "paths into the schema names and every generated client. Share one class or give each its own name, "
                "then generate this file again.",
            )
            for class_name, schemas in schemas_by_class.items()
            if len(schemas) > 1
        ]


def _key_line(source: str, *, key: str) -> int:
    match = re.search(rf'"{re.escape(key)}"\s*:', source)
    return 1 if match is None else source.count("\n", 0, match.start()) + 1
