/** @fileoverview require-maximum-fraction-digits — the documentation and executable examples of `@sarj/require-maximum-fraction-digits`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_MAXIMUM_FRACTION_DIGITS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Name `maximumFractionDigits` beside a smaller `minimumFractionDigits`.",
  rationale: "`minimumFractionDigits: 2` only adds zeros. Without a maximum, `Intl` shows up to three digits, so 10.5 becomes 10.50 but a third of 100 becomes 33.333. Amounts that were divided, converted or taxed then stand out from their neighbours, while test data with whole cents looks right.",
  remediation: "Add `maximumFractionDigits` with the same number, or with the largest number of digits you want to show. For money, `style: \"currency\"` with the currency picks both limits: two digits for SAR, three for KWD. There is no autofix because the shown digits change, and a currency with three decimals needs all of them.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Reports the options of `toLocaleString()` and `Intl.NumberFormat` when `minimumFractionDigits` is 1 or 2, written there or in an earlier constant of the same file, and no other option limits the digits.",
    "Not reported: `style: \"currency\"` and `style: \"percent\"`, which have a lower default, a style or minimum that is only known at run time, options with a spread or a computed key, and a named options object that is changed or read by property.",
    "Reported even when the value was rounded to two digits before. Nothing wrong shows then, until someone formats another value.",
    "Options passed to other formatters, such as an internationalization library, are not checked. Tests, stories, scripts and generated files are excluded.",
  ],
  references: [
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Intl/NumberFormat/NumberFormat#maximumfractiondigits",
  ],
  examples: [
    {
      id: "minimum-alone",
      title: "A third of 100 shows as 33.333",
      outcome: "match",
      files: [{ path: "src/share.ts", source: "export function share(total: number, people: number): string {\n  return (total / people).toLocaleString(\"en-US\", { minimumFractionDigits: 2 });\n}\n" }],
      focusPath: "src/share.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "both-limits",
      title: "Both limits give 33.33 and 10.50",
      outcome: "no-match",
      files: [{ path: "src/share.ts", source: "export function share(total: number, people: number): string {\n  return (total / people).toLocaleString(\"en-US\", { minimumFractionDigits: 2, maximumFractionDigits: 2 });\n}\n" }],
      focusPath: "src/share.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
