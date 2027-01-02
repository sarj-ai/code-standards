from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

from sarj_standards.libs.diagnostics import Diagnostic, Location, Region, Severity, SourceDocument


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path


RULES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "@sarj/no-dead-vendor-property": "Delete vendor properties that no supported browser reads, such as -ms-overflow-style.",
        "@sarj/no-fixed-font-size": "Use a relative font-size (such as rem or em) instead of a fixed absolute length in font shorthands or font-size declarations.",
        "@sarj/no-fixed-line-height": "Use a unitless or font-relative line-height instead of a fixed absolute length such as px.",
        "@sarj/no-layout-animation": "Avoid animating layout-affecting positioning or spacing properties in CSS transitions and keyframes; animate transform or translate instead.",
        "@sarj/no-literal-color-outside-token": "Use theme tokens instead of literal colors outside custom-property definitions.",
        "@sarj/no-modern-shorthand-reset": "Declare animation timelines/ranges and discrete transition behavior after resetting shorthands.",
        "@sarj/no-unlayered-tailwind-base": "Wrap unlayered universal and element base styles in @layer base when importing Tailwind CSS v4.",
        "@sarj/no-unsafe-outline-none": "Avoid removing focus outlines without providing a visible focus-visible indicator.",
        "@sarj/prefer-axis-shorthand": "Use one axis or box shorthand, such as margin-block, instead of two declarations.",
        "@sarj/prefer-media-query-range": "Combine lower and upper bounds on one media feature into a single range, such as (40rem <= width < 64rem).",
        "@sarj/require-reduced-motion-guard": "Pair custom keyframes, infinite animations, and scroll-behavior: smooth with a prefers-reduced-motion media query.",
        "alpha-value-notation": "Use percentage notation for alpha values in color functions.",
        "annotation-no-unknown": "Use only known CSS annotations, such as !important.",
        "at-charset-rule-no-invalid": "Write @charset exactly as the parser requires, first in the file.",
        "at-rule-descriptor-no-unknown": "Use only descriptors that the at-rule defines.",
        "at-rule-descriptor-value-no-unknown": "Use only values that the at-rule descriptor accepts.",
        "at-rule-no-deprecated": "Avoid deprecated at-rules.",
        "at-rule-no-unknown": "Use only standard or Tailwind at-rules.",
        "at-rule-no-vendor-prefix": "Use standard at-rules instead of vendor-prefixed ones.",
        "at-rule-prelude-no-invalid": "Give each at-rule a valid prelude.",
        "block-no-empty": "Remove empty blocks.",
        "block-no-redundant-nested-style-rules": "Remove nested style rules that only repeat their parent selector.",
        "color-function-alias-notation": "Write rgb() and hsl(), which accept alpha, instead of rgba() and hsla().",
        "color-function-notation": "Use modern space-separated CSS color function notation.",
        "color-hex-length": "Use short 3- or 4-digit hex color notation when channels repeat.",
        "color-no-invalid-hex": "Use syntactically valid hexadecimal colors.",
        "comment-no-empty": "Remove empty comments.",
        "custom-property-no-missing-var-function": "Read custom property values through var().",
        "declaration-block-no-duplicate-custom-properties": "Declare each custom property once per block.",
        "declaration-block-no-duplicate-properties": "Avoid duplicate CSS properties in the same declaration block.",
        "declaration-block-no-redundant-longhand-properties": "Use the shorthand when every longhand is declared.",
        "declaration-block-no-shorthand-property-overrides": (
            "Keep a shorthand from silently resetting an earlier longhand, including ordinary animation longhands."
        ),
        "declaration-no-important": "Avoid !important declarations in stylesheets.",
        "declaration-property-value-disallowed-list": (
            "Prefer scalable typography over plain pixel font sizes, targeted transitions over transition: all, and dvh/svh over 100vh."
        ),
        "declaration-property-value-keyword-no-deprecated": "Avoid deprecated property keywords.",
        "font-family-no-duplicate-names": "Avoid duplicate font families.",
        "font-family-no-missing-generic-family-keyword": "End each font family list with a generic family.",
        "font-weight-notation": "Use numeric font weights.",
        "function-calc-no-unspaced-operator": "Separate CSS calculation operators with required whitespace.",
        "function-linear-gradient-no-nonstandard-direction": "Use standard linear-gradient directions.",
        "function-name-case": "Write CSS function names in lower case.",
        "function-no-unknown": "Use only known CSS or Tailwind functions.",
        "function-url-no-scheme-relative": "Avoid scheme-relative URLs.",
        "function-url-quotes": "Quote url() arguments to avoid unquoted whitespace and punctuation hazards.",
        "hue-degree-notation": "Use explicit angle units for hue values in color functions.",
        "import-notation": "Import stylesheets with a string.",
        "keyframe-block-no-duplicate-selectors": "Avoid duplicate selectors within one keyframe definition.",
        "keyframe-declaration-no-important": "Avoid ignored important declarations in keyframes.",
        "length-zero-no-unit": "Omit length units on zero values.",
        "media-feature-name-no-unknown": "Use only known media features.",
        "media-feature-name-no-vendor-prefix": "Use standard media features instead of vendor-prefixed ones.",
        "media-feature-name-value-no-unknown": "Use only values that the media feature accepts.",
        "media-feature-range-notation": "Use range comparisons in media queries, such as (width >= 48rem) instead of (min-width: 48rem).",
        "media-query-no-invalid": "Use syntactically valid media queries.",
        "media-type-no-deprecated": "Avoid deprecated media types.",
        "named-grid-areas-no-invalid": "Use rectangular and complete named grid areas.",
        "no-duplicate-at-import-rules": "Import each stylesheet once.",
        "no-duplicate-selectors": "Avoid repeating the same selector across rules in a stylesheet.",
        "no-empty-source": "Remove empty stylesheets.",
        "no-invalid-double-slash-comments": "Use /* */ comments; CSS does not support //.",
        "no-invalid-position-at-import-rule": "Place @import before other rules, where browsers apply it.",
        "no-irregular-whitespace": "Avoid irregular whitespace characters.",
        "property-disallowed-list": "Prefer logical CSS properties (inline-start/inline-end) over physical left/right properties.",
        "property-no-deprecated": "Avoid deprecated properties.",
        "property-no-unknown": "Use only known CSS properties.",
        "property-no-vendor-prefix": "Use the standard property where every supported browser has dropped the -webkit- prefix.",
        "selector-anb-no-unmatchable": "Avoid An+B selectors that can never match.",
        "selector-attribute-quotes": "Quote attribute selector values to avoid identifier syntax traps.",
        "selector-max-id": "Use class selectors or supported data attributes to keep CSS overrides low-specificity.",
        "selector-no-deprecated": "Avoid deprecated selectors.",
        "selector-no-invalid": "Use syntactically valid selectors.",
        "selector-no-unmatchable": "Avoid selectors that can never match.",
        "selector-no-vendor-prefix": "Use standard selectors instead of vendor-prefixed ones.",
        "selector-pseudo-class-no-unknown": "Use only known pseudo-classes.",
        "selector-pseudo-element-colon-notation": "Write pseudo-elements with two colons.",
        "selector-pseudo-element-no-unknown": "Use only known pseudo-elements.",
        "selector-type-case": "Write type selectors in lower case.",
        "selector-type-no-unknown": "Use only known HTML, SVG or custom elements.",
        "shorthand-property-no-redundant-values": "Remove repeated values from shorthands.",
        "string-no-newline": "Keep strings on one line; an unescaped newline ends them.",
        "syntax-string-no-invalid": "Use valid syntax strings in @property.",
        "unit-no-unknown": "Use only known units.",
        "value-keyword-layout-mappings": "Prefer logical CSS value keywords (start/end, inline-start/inline-end, block/inline) over physical ones.",
        "value-no-invalid": "Use syntactically valid values.",
        "value-no-vendor-prefix": "Use standard values instead of vendor-prefixed ones.",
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
