import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_standards.libs.linting.text_paths import is_openapi_json_name
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._openapi_schemas import json_key_line, openapi_schema_names
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path


_EXAMPLE_PATH: Final = "openapi.json"
_GENERIC_NAME_RE: Final = re.compile(
    r"(?!Body_)(?P<generic>_*[A-Z][A-Za-z0-9]*)_+[A-Za-z0-9]\w*_(?:-(?:Input|Output))?", re.ASCII
)
_GENERATED_NAME = """\
{
  "openapi": "3.1.0",
  "components": {
    "schemas": {
      "Page_Order_": { "properties": { "total": { "type": "integer" } }, "type": "object" }
    }
  }
}
"""


@final
class OpenapiGenericSchemaName(Rule):
    id = "openapi-generic-schema-name"
    documentation = RuleMeta(
        code="SARJ368",
        default_level=DefaultLevel.WARNING,
        summary="Name each variant of a generic model that an API publishes.",
        rationale=(
            "Pydantic builds the schema name of `Page[Order]` by replacing the brackets with underscores, so the API "
            "publishes `Page_Order_`. Some client generators turn a longer one, such as `Setting_Union_int__float__`, "
            "into a type called `SettingUnionIntFloat`. The name spells out a Python annotation, and it changes when "
            "somebody rewrites that annotation although the data stays the same."
        ),
        remediation=(
            "Name the variant with a `type` statement, such as `type OrderPage = Page[Order]`, and use that name in "
            "every route and model that publishes it. A request body needs `Annotated[OrderPage, Body()]`. Pydantic "
            "then calls the schema `OrderPage`, and the Python objects stay the same. Overriding "
            "`model_parametrized_name` changes only the schema's title. Generate "
            "the OpenAPI file and its clients again."
        ),
        category=RuleCategory.MAINTAINABILITY,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/*openapi*.json",),
        references=(
            "https://docs.pydantic.dev/latest/concepts/models/#generic-models",
            "https://docs.pydantic.dev/latest/concepts/types/#named-type-aliases",
            "https://fastapi.tiangolo.com/advanced/generate-clients/",
        ),
        examples={
            "generated-name": RuleExample(
                title="The schema name of `Page[Order]` is built from its brackets",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _GENERATED_NAME},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "chosen-name": RuleExample(
                title="A `type` statement names the variant",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _GENERATED_NAME.replace("Page_Order_", "OrderPage")},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            "Reads JSON files whose name contains `openapi` and that have a top-level `openapi` version.",
            (
                "Reports once per file and per name before the first underscore, at the first variant. Every variant "
                "needs its own name, and generic classes called `User_Page` and `User_Item` are reported together."
            ),
            "Skips `Body_` names, which FastAPI gives to forms, and names that start with a lowercase letter.",
            "Cannot see the Python code, so there is no automatic fix.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if not is_openapi_json_name(path.name) or ('_"' not in source and "_-" not in source):
            return []
        variants: dict[str, str] = {}
        for schema in openapi_schema_names(source):
            if (match := _GENERIC_NAME_RE.fullmatch(schema)) is not None:
                variants.setdefault(match["generic"], schema)
        return [
            Finding(
                path,
                json_key_line(source, key=schema),
                self.documentation.code,
                f"The schema name `{schema}` is built from the brackets of a generic type. Name each published "
                "variant with a `type` statement, such as `type OrderPage = Page[Order]`, then generate this file "
                "again.",
            )
            for schema in variants.values()
        ]
