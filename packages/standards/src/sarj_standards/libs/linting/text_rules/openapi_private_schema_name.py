import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_standards.libs.linting.text_paths import is_openapi_json_name
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._openapi_schemas import json_key_line, openapi_schema_names
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path


_EXAMPLE_PATH: Final = "openapi.json"
_PRIVATE_NAME_RE: Final = re.compile(
    r"(?!_+[a-z]\w*?__)(?P<name>_+[A-Za-z]\w*?)(?:_\w+_)?(?:-(?:Input|Output))?", re.ASCII
)
_PRIVATE_SCHEMA = """\
{
  "openapi": "3.1.0",
  "components": {
    "schemas": {
      "_RefundRequest": { "properties": { "reason": { "type": "string" } }, "type": "object" }
    }
  }
}
"""


@final
class OpenapiPrivateSchemaName(Rule):
    id = "openapi-private-schema-name"
    documentation = RuleMeta(
        code="SARJ362",
        default_level=DefaultLevel.WARNING,
        summary="Give a model that an API publishes a public name.",
        rationale=(
            "FastAPI publishes a model under its Python name, so a model called `_RefundRequest` is part of the API "
            "reference and of every generated client. The underscore tells its author that only this module uses it "
            "and that renaming it is safe. Some client generators also drop the underscore, so `_Verdict` and `Verdict` in "
            "one file compete for the same client type."
        ),
        remediation=(
            "Rename the class or `type` alias without the underscore, then generate the OpenAPI file and its clients "
            "again. If the file already has a schema with that name, choose a name that says how the two differ."
        ),
        category=RuleCategory.MAINTAINABILITY,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/*openapi*.json",),
        references=(
            "https://peps.python.org/pep-0008/#public-and-internal-interfaces",
            "https://docs.pydantic.dev/latest/concepts/types/#named-type-aliases",
            "https://fastapi.tiangolo.com/advanced/generate-clients/",
        ),
        examples={
            "private-model": RuleExample(
                title="A private class name is part of the published API",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _PRIVATE_SCHEMA},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "public-model": RuleExample(
                title="The model has a public name",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _PRIVATE_SCHEMA.replace("_RefundRequest", "RefundRequest")},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            "Reads JSON files whose name contains `openapi` and that have a top-level `openapi` version.",
            (
                "Reports a name once when the file holds separate input and output schemas for it, or a generic class "
                "with several type arguments."
            ),
            "Skips names that carry a module path, which `openapi-schema-module-path` reads.",
            "Cannot see the Python code or whether a client is published, so there is no automatic fix.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if not is_openapi_json_name(path.name) or '"_' not in source:
            return []
        schemas = openapi_schema_names(source)
        private: dict[str, str] = {}
        for schema in schemas:
            if (match := _PRIVATE_NAME_RE.fullmatch(schema)) is not None:
                private.setdefault(match["name"], schema)
        return [
            Finding(
                path,
                json_key_line(source, key=schema),
                self.documentation.code,
                f"The API publishes the private Python name `{name}`. {_advice(name.lstrip('_'), schemas=schemas)}, "
                "then generate this file again.",
            )
            for name, schema in private.items()
        ]


def _advice(public: str, *, schemas: tuple[str, ...]) -> str:
    if public in {schema.removesuffix("-Input").removesuffix("-Output") for schema in schemas}:
        return f"`{public}` is already another schema, so choose a name that says how the two differ"
    return f"Rename the class or `type` alias to `{public}`"
