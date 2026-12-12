from __future__ import annotations

import re
from typing import TYPE_CHECKING, ClassVar, Final, final, override

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from sarj_standards.libs.json_boundary import parse_jsonc
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path


_TSCONFIG_NAME: Final = re.compile(r"tsconfig(?:\.[\w.-]+)?\.json")
_MANAGED_PREFIX: Final = "@sarj/tsconfig"
_EXAMPLE_PATH: Final = "tsconfig.json"


class _CompilerOptions(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", frozen=True)

    strict: StrictBool | None = None
    strict_null_checks: StrictBool | None = Field(default=None, alias="strictNullChecks")
    no_unchecked_indexed_access: StrictBool | None = Field(default=None, alias="noUncheckedIndexedAccess")
    exact_optional_property_types: StrictBool | None = Field(default=None, alias="exactOptionalPropertyTypes")
    no_implicit_any: StrictBool | None = Field(default=None, alias="noImplicitAny")
    erasable_syntax_only: StrictBool | None = Field(default=None, alias="erasableSyntaxOnly")
    skip_lib_check: StrictBool | None = Field(default=None, alias="skipLibCheck")

    def relaxed_false_flags(self) -> tuple[str, ...]:
        checks = (
            ("strict", self.strict),
            ("strictNullChecks", self.strict_null_checks),
            ("noUncheckedIndexedAccess", self.no_unchecked_indexed_access),
            ("exactOptionalPropertyTypes", self.exact_optional_property_types),
            ("noImplicitAny", self.no_implicit_any),
            ("erasableSyntaxOnly", self.erasable_syntax_only),
        )
        return tuple(flag for flag, value in checks if value is False)


class _TsConfigDocument(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", frozen=True)

    extends: str | tuple[str, ...] | None = None
    compiler_options: _CompilerOptions | None = Field(default=None, alias="compilerOptions")

    def extends_managed_tsconfig(self) -> bool:
        match self.extends:
            case str() as parent:
                entries: tuple[str, ...] = (parent,)
            case tuple() as parents:
                entries = parents
            case _:
                return False
        return any(item == _MANAGED_PREFIX or item.startswith(f"{_MANAGED_PREFIX}/") for item in entries)


def _line_for_option(source: str, option: str) -> int:
    pattern = re.compile(rf'"{re.escape(option)}"\s*:')
    compiler_options_line = 0
    for number, raw in enumerate(source.splitlines(), start=1):
        if '"compilerOptions"' in raw and compiler_options_line == 0:
            compiler_options_line = number
        if compiler_options_line > 0 and pattern.search(raw):
            return number
    return compiler_options_line if compiler_options_line > 0 else 1


@final
class NoTsconfigStrictnessRelaxation(Rule):
    id = "no-tsconfig-strictness-relaxation"
    documentation = RuleMeta(
        code="SARJ332",
        default_level=DefaultLevel.WARNING,
        summary="Reject tsconfig overrides that relax @sarj/tsconfig strictness flags.",
        rationale=(
            "Extending `@sarj/tsconfig/*` and then disabling strict compiler flags or enabling `skipLibCheck` "
            "silently reopens soundness holes across the TypeScript project."
        ),
        remediation=(
            "Remove the strictness relaxation override from `compilerOptions` and fix the underlying type errors "
            "or adopt `@sarj/tsconfig/react.json` / `@sarj/tsconfig/next.json` for frontend emit defaults."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/tsconfig.json", "**/tsconfig.*.json"),
        limitations=(
            (
                "Inspects `tsconfig.json` and `tsconfig.*.json` files whose `extends` directly references "
                "`@sarj/tsconfig/*`. Transitive local chains are additionally verified by `code-standards doctor`."
            ),
            "Malformed JSONC documents are ignored.",
        ),
        references=("https://www.typescriptlang.org/tsconfig/",),
        examples={
            "relaxed-strict-flag": RuleExample(
                title="Do not disable strictness flags when extending @sarj/tsconfig",
                outcome=ExpectedOutcome.MATCH,
                files={
                    _EXAMPLE_PATH: (
                        '{\n  "extends": "@sarj/tsconfig/react.json",\n'
                        '  "compilerOptions": {\n    "strictNullChecks": false\n  }\n}\n'
                    )
                },
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "preserved-strict-flags": RuleExample(
                title="Preserve all strictness flags inherited from @sarj/tsconfig",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    _EXAMPLE_PATH: (
                        '{\n  "extends": "@sarj/tsconfig/react.json",\n'
                        '  "compilerOptions": {\n    "paths": { "@/*": ["./src/*"] }\n  }\n}\n'
                    )
                },
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if _TSCONFIG_NAME.fullmatch(path.name) is None:
            return []
        try:
            document = _TsConfigDocument.model_validate(parse_jsonc(source))
        except ValueError, RecursionError, ValidationError:
            return []
        if not document.extends_managed_tsconfig() or document.compiler_options is None:
            return []
        findings = [
            Finding(
                path=path,
                line=_line_for_option(source, flag),
                code=self.documentation.code,
                message=(
                    f"`compilerOptions.{flag}: false` relaxes `@sarj/tsconfig` strictness; "
                    "remove this override so strict type checking remains enforced."
                ),
            )
            for flag in document.compiler_options.relaxed_false_flags()
        ]
        if document.compiler_options.skip_lib_check is True:
            findings.append(
                Finding(
                    path=path,
                    line=_line_for_option(source, "skipLibCheck"),
                    code=self.documentation.code,
                    message=(
                        "`compilerOptions.skipLibCheck: true` weakens `@sarj/tsconfig` type checking; "
                        "remove this override."
                    ),
                )
            )
        return findings
