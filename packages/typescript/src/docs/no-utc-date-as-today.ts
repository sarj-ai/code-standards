/** @fileoverview no-utc-date-as-today — the documentation and executable examples of `@sarj/no-utc-date-as-today`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UTC_DATE_AS_TODAY_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not read today's date from toISOString, which is in UTC.",
  rationale:
    "`toISOString()` is always in UTC. Riyadh is three hours ahead, so from 00:00 to 03:00 the date that `new Date().toISOString().slice(0, 10)` gives there is still yesterday's. A model is told the wrong date, a form starts on the wrong day, and an order is dated a day early. Nobody sees it in office hours.",
  remediation:
    'Name the zone: `new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Riyadh", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date())` gives a date like `2026-12-31`. If you mean the UTC date, write `timeZone: "UTC"`. If the date is compared with other dates, change both sides together: a Riyadh day and a UTC day do not match. For yesterday or tomorrow, format today first and then move that date, because subtracting 24 hours before formatting can skip a day where the clocks change.',
  category: "correctness",
  autofix: "none",
  limitations: [
    "Reports `.slice(0, 10)`, `.substring(0, 10)` and `.split(\"T\")[0]` of `toISOString()` when the date is the current moment, or one day before or after it. Constants of the same file, parameters with the default `new Date()` and `(now ?? new Date())` are followed.",
    "Reported only when the day reaches a sentence in a template, a field of an object, a JSX attribute, a `useState` default, or a comparison with `<`, `<=`, `>` or `>=`. It is followed through constants and functions of the same file. A day that is returned, passed to an imported function, bound to SQL or joined with `+` is not reported.",
    "Not reported when any use shows that the other days are in UTC too: `===`, a lookup, a comparison with `.slice(0, 10)` of data, or `${day}T00:00:00Z`. Both sides can still be wrong for a reader in Riyadh, but changing one of them makes it worse.",
    "Not reported in file names, paths, keys and SQL text, in a field called `id`, `key`, `lastmod` or `lastModified`, or when an enclosing name, the sentence, a field beside it, or a comment on the line or the line above says UTC. An offset such as `UTC+3` does not count. Also not reported when the same ISO string is cut for its time too, as in `iso.slice(11, 16)`, even if both are shown to a reader in Riyadh: a new date beside the old time would be a day off.",
    "Reported even though UTC is right: a comparison with a full UTC timestamp, a comparison that goes through an object field, a callback or a helper function, a counter stored by UTC day, a date and a time that are each cut from their own `toISOString()`, SQL and its values in one object, `Date.parse(day)`, SQL in small letters, a sitemap written as text, and a file name with spaces.",
    "A parameter with the default `new Date()` is reported even when a caller passes a date that is already moved. A parameter with the default `new Date().toISOString()` is not.",
    "Any other shift, such as `+ RIYADH_OFFSET_MS` or `setHours`, is taken for a time zone added by hand. Dates further away than one day, dates moved with `setDate`, and other ways to cut the day, such as `.replace(/T.*/, \"\")`, are not checked.",
    "Tests, stories, generated files, scripts, and files or folders whose name starts with seed, mock or fixture are excluded.",
  ],
  references: [
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Date/toISOString",
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Intl/DateTimeFormat/DateTimeFormat#timezone",
  ],
  examples: [
    {
      id: "riyadh-date",
      title: "Name the time zone of the date",
      outcome: "no-match",
      files: [{
        path: "src/prompt.ts",
        source: 'const RIYADH_DATE = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Riyadh", year: "numeric", month: "2-digit", day: "2-digit" });\n\nexport function systemPrompt(): string {\n  return `Today is ${RIYADH_DATE.format(new Date())}.`;\n}\n',
      }],
      focusPath: "src/prompt.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "utc-date",
      title: "Until 03:00 in Riyadh this is yesterday",
      outcome: "match",
      files: [{
        path: "src/prompt.ts",
        source: "export function systemPrompt(): string {\n  const today = new Date().toISOString().slice(0, 10);\n  return `Today is ${today}.`;\n}\n",
      }],
      focusPath: "src/prompt.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
