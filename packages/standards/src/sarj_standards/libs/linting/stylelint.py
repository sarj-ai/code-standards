from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

from sarj_standards.libs.diagnostics import Diagnostic, Location, Region, Severity, SourceDocument


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


RULES = MappingProxyType(
    {
        "@sarj/no-literal-color-outside-token": "Use theme tokens instead of literal colors outside custom-property definitions.",
        "@sarj/no-modern-shorthand-reset": "Declare animation timelines/ranges and discrete transition behavior after resetting shorthands.",
        "@sarj/no-unsafe-outline-none": "Avoid removing focus outlines without providing a visible focus-visible indicator.",
        "@sarj/require-reduced-motion-guard": "Pair custom keyframes and infinite animations with a prefers-reduced-motion media query.",
        "alpha-value-notation": "Use percentage notation for alpha values in color functions.",
        "color-function-notation": "Use modern space-separated CSS color function notation.",
        "color-no-invalid-hex": "Use syntactically valid hexadecimal colors.",
        "custom-property-no-missing-var-function": "Read custom property values through var().",
        "declaration-block-no-duplicate-properties": "Avoid duplicate CSS properties in the same declaration block.",
        "declaration-block-no-shorthand-property-overrides": (
            "Keep a shorthand from silently resetting an earlier longhand, including ordinary animation longhands."
        ),
        "declaration-no-important": "Avoid !important declarations in stylesheets.",
        "declaration-property-value-disallowed-list": (
            "Prefer scalable typography over plain pixel font sizes, targeted transitions over transition: all, and dvh/svh over 100vh."
        ),
        "font-family-no-duplicate-names": "Avoid duplicate font families.",
        "function-calc-no-unspaced-operator": "Separate CSS calculation operators with required whitespace.",
        "function-linear-gradient-no-nonstandard-direction": "Use standard linear-gradient directions.",
        "hue-degree-notation": "Use explicit angle units for hue values in color functions.",
        "keyframe-block-no-duplicate-selectors": "Avoid duplicate selectors within one keyframe definition.",
        "keyframe-declaration-no-important": "Avoid ignored important declarations in keyframes.",
        "length-zero-no-unit": "Omit length units on zero values.",
        "media-feature-range-notation": "Use range comparisons in media queries, such as (width >= 48rem) instead of (min-width: 48rem).",
        "media-query-no-invalid": "Use syntactically valid media queries.",
        "named-grid-areas-no-invalid": "Use rectangular and complete named grid areas.",
        "no-duplicate-selectors": "Avoid repeating the same selector across rules in a stylesheet.",
        "property-disallowed-list": "Prefer logical CSS properties (inline-start/inline-end) over physical left/right properties.",
        "selector-max-id": "Use class selectors or supported data attributes to keep CSS overrides low-specificity.",
    }
)


class _Warning(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, strict=True)

    line: int = Field(ge=1)
    column: int = Field(ge=1)
    end_line: int | None = Field(  # sarj-noqa: SARJ541 -- Preserve independent upstream span coordinates.
        default=None, ge=1, alias="endLine"
    )
    end_column: int | None = Field(default=None, ge=1, alias="endColumn")
    rule: str | None
    severity: Literal["warning", "error"]
    text: str


class _Issue(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, strict=True)

    text: str


class _Result(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, strict=True)

    source: str
    warnings: tuple[_Warning, ...]
    ignored: bool = False
    invalid_option_warnings: tuple[_Issue, ...] = Field(default=(), alias="invalidOptionWarnings")
    parse_errors: tuple[_Issue, ...] = Field(default=(), alias="parseErrors")


class _Results(RootModel[list[_Result]]):
    pass


def parse(payload: str, *, root: Path, selected: Sequence[str]) -> tuple[Diagnostic, ...]:
    repository = root.resolve()
    expected = {(repository / path).resolve() for path in selected}
    seen: set[Path] = set()
    diagnostics: list[Diagnostic] = []
    for result in _Results.model_validate_json(payload).root:
        path = (repository / result.source).resolve()
        if path not in expected or path in seen or not path.is_relative_to(repository):
            message = "Stylelint returned an unexpected or repeated source path"
            raise ValueError(message)
        if result.ignored or result.invalid_option_warnings or result.parse_errors:
            message = "Stylelint did not analyze a selected source or rejected its configuration"
            raise ValueError(message)
        seen.add(path)
        document = SourceDocument.read(path)
        diagnostics.extend(_diagnostic(warning, document, repository) for warning in result.warnings)
    if seen != expected:
        message = "Stylelint omitted selected CSS sources from its structured report"
        raise ValueError(message)
    return tuple(diagnostics)


def _diagnostic(warning: _Warning, document: SourceDocument, root: Path) -> Diagnostic:
    start = document.utf16_point(line=warning.line - 1, character=warning.column - 1)
    end = (
        document.utf16_point(line=warning.end_line - 1, character=warning.end_column - 1)
        if warning.end_line is not None and warning.end_column is not None
        else start
    )
    if start is None or end is None:
        message = "Stylelint returned a location outside its selected CSS source"
        raise ValueError(message)
    rule = warning.rule or "CssSyntaxError"
    if rule not in RULES and rule != "CssSyntaxError":
        message = "Stylelint reported a rule outside the managed preset"
        raise ValueError(message)
    return Diagnostic(
        rule,
        warning.text,
        Severity(warning.severity),
        "stylelint",
        Location(document.path.relative_to(root).as_posix(), region=Region(start, end)),
        rule_id=rule,
        help_url=(
            "https://github.com/sarj-ai/code-standards/tree/main/plugins/sarj-skills/skills/lint-rule-generator/references/modern-web-guidance.md"
            if rule.startswith("@sarj/")
            else f"https://stylelint.io/user-guide/rules/{rule}/"
            if rule in RULES
            else None
        ),
    )
