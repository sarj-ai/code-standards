/** @fileoverview no-ambient-locale-format — the documentation and executable examples of `@sarj/no-ambient-locale-format`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_AMBIENT_LOCALE_FORMAT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Name the locale when frontend code formats dates and numbers.",
  rationale: "Without a locale, `toLocaleString()` and the `Intl` formatters use the runtime's own. An English page then shows 03/12 to one viewer and 12/03 to another, or Arabic digits beside English words, and the server's text can differ from the browser's during hydration.",
  remediation: "Pass the locale the interface is written in, such as `toLocaleString(\"en-US\")`, or call the app's shared date and number formatter. There is no autofix because naming a locale changes the text some viewers see.",
  category: "correctness",
  limitations: [
    "Checks `toLocaleString`, `toLocaleDateString`, `toLocaleTimeString` and the `Intl` formatters that produce text. A missing first argument, `undefined`, `[]` and `\"default\"` all count as no locale. A variable passed as the locale is trusted.",
    "Skips formatters read only through `resolvedOptions()`, files that define a method of the same name, tests, stories, scripts, generated files, and `.ts` or `.js` files of packages without a frontend framework.",
    "The rule is syntactic: it cannot tell an imported class with its own `toLocaleString()` from a date or a number.",
  ],
  examples: [
    {
      id: "browser-locale",
      title: "The viewer's browser picks the date order and the digits",
      outcome: "match",
      files: [{ path: "src/updated-at.tsx", source: "export function UpdatedAt({ at, calls }: { at: Date; calls: number }) { return <p>Updated {at.toLocaleDateString()} after {calls.toLocaleString()} calls</p>; }" }],
      focusPath: "src/updated-at.tsx",
      expectedCount: 2,
      public: true,
    },
    {
      id: "interface-locale",
      title: "Every viewer sees the interface's locale",
      outcome: "no-match",
      files: [{ path: "src/updated-at.tsx", source: "export function UpdatedAt({ at, calls }: { at: Date; calls: number }) { return <p>Updated {at.toLocaleDateString(\"en-US\")} after {calls.toLocaleString(\"en-US\")} calls</p>; }" }],
      focusPath: "src/updated-at.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
