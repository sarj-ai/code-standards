/** @fileoverview no-ambient-locale-format — the documentation and executable examples of `@sarj/no-ambient-locale-format`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_AMBIENT_LOCALE_FORMAT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Name the locale when frontend code formats dates and numbers.",
  rationale: "Without a locale, `toLocaleString()` and the `Intl` formatters use the runtime's own. An English page then shows 03/12 to one viewer and 12/03 to another, or Arabic digits beside English words, and the server's text can differ from the browser's during hydration. `ar-SA` leaves the calendar open: its default changed from Hijri to Gregorian in CLDR 46, so Node.js 22.9 shows ١٣ رجب for the day that Node.js 22.12 shows as ٢٢ ديسمبر, and browsers differ in the same way.",
  remediation: "Pass the locale the interface is written in, such as `toLocaleString(\"en-US\")`, or call the app's shared date and number formatter. Give an `ar-SA` date its calendar, such as `calendar: \"gregory\"` or `ar-SA-u-ca-islamic-umalqura`. There is no autofix because naming a locale or a calendar changes the text some viewers see.",
  category: "correctness",
  limitations: [
    "Checks `toLocaleString`, `toLocaleDateString`, `toLocaleTimeString` and the `Intl` formatters that produce text. A missing first argument, `undefined`, `[]` and `\"default\"` all count as no locale. A variable passed as the locale is trusted, unless it is a constant that can be `ar-SA`.",
    "Reports `ar-SA` without a calendar only where a day, month, year or era shows. Numbers, clock times and weekdays are the same in every calendar. A locale from a parameter, a `let` or a lookup table is trusted, and so are options that are spread, chosen by a condition, changed later or from elsewhere. `toLocaleString()` counts as a date only on `new Date()` or with an option that numbers do not have.",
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
    {
      id: "saudi-date-without-calendar",
      scenarioId: "saudi-calendar",
      title: "The browser's version picks Hijri or Gregorian",
      outcome: "match",
      files: [{ path: "src/due-date.tsx", source: "export function DueDate({ at }: { at: Date }) { return <p>{at.toLocaleDateString(\"ar-SA\", { day: \"numeric\", month: \"long\" })}</p>; }" }],
      focusPath: "src/due-date.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "saudi-date-with-calendar",
      scenarioId: "saudi-calendar",
      title: "The date names its calendar",
      outcome: "no-match",
      files: [{ path: "src/due-date.tsx", source: "export function DueDate({ at }: { at: Date }) { return <p>{at.toLocaleDateString(\"ar-SA\", { calendar: \"gregory\", day: \"numeric\", month: \"long\" })}</p>; }" }],
      focusPath: "src/due-date.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
