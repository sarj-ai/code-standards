/** @fileoverview no-month-shift-overflow — the documentation and executable examples of `@sarj/no-month-shift-overflow`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_MONTH_SHIFT_OVERFLOW_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Keep a date that is moved by months or years inside the intended month.",
  rationale:
    "`setMonth`, `setFullYear` and `new Date(year, month, day)` keep the day of the month, and a day that the new month lacks runs into the next one. One month before 31 March 2026 becomes 3 March, so a statement for the last month leaves out the first three days. One month after 31 January 2026 becomes 3 March, and February is skipped. One year after 29 February 2024 becomes 1 March 2025, shifting annual renewals and retention dates into March. The code works on most days and fails only at month ends or leap days.",
  remediation:
    "Go back to the last day of the intended month when the day has changed: `const day = date.getDate(); date.setMonth(date.getMonth() - 1); if (date.getDate() !== day) date.setDate(0);` (and the same repair after `setFullYear(date.getFullYear() + years)`). If only the month or year matters, pass a fixed day such as day 1: `date.setMonth(date.getMonth() - 1, 1)`. `subMonths`, `addMonths`, `subYears` and `addYears` from date-fns and `Temporal` do this for you. Use the UTC methods throughout if the date is read in UTC. There is no autofix because only you know whether you need the day or only the month.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Reports `setMonth`, `setUTCMonth`, `setFullYear`, `setUTCFullYear`, `new Date(...)` and `Date.UTC(...)` with a day from `getDate()` or `getUTCDate()`, when the month is counted from `getMonth()` or `getUTCMonth()`, or the year is counted from `getFullYear()` or `getUTCFullYear()` (unless the month is a fixed non-February literal). Constants are followed. A month or year from another source, such as a number field, is not reported.",
    "Not reported: a date set to a common day (1 to 28) before the move with `setDate`, `setMonth` or `setFullYear`, or repaired after the move (such as `if (date.getDate() !== day) date.setDate(0)` or a clamp). An unconditional fixed day set in the same block after the move does not count, because `date.setDate(1)` then works on the wrong month.",
    "Not reported: a date that visibly starts on a day every month has, such as `new Date(year, month, 1)` or `` new Date(`${month}-01`) ``, a date named after a month, unless the name starts with a word such as `last` or `next`, and a date made by a helper with a name such as `startOfMonth`.",
    "Not reported although it can overflow: a month or year kept in a `let` or chosen by a condition.",
    "Reported even though it is right: a date that holds the first of a month or a non-February date without showing it, such as a parameter called `cursor`, and a date guarded by `if (date.getDate() !== 1) return;`. Pass a fixed day to make that visible.",
    "Tests, stories and generated files are excluded.",
  ],
  references: [
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Date/setMonth",
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Date/setFullYear",
  ],
  examples: [
    {
      id: "window-start",
      title: "On 31 March the statement starts on 3 March",
      outcome: "match",
      files: [{
        path: "src/statement.ts",
        source: "export function monthsBefore(now: Date, months: number): Date {\n  const start = new Date(now);\n  start.setMonth(start.getMonth() - months);\n  return start;\n}\n",
      }],
      focusPath: "src/statement.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "window-start-clamped",
      title: "On 31 March the statement starts on the last day of February",
      outcome: "no-match",
      files: [{
        path: "src/statement.ts",
        source: "export function monthsBefore(now: Date, months: number): Date {\n  const start = new Date(now);\n  start.setMonth(start.getMonth() - months);\n  if (start.getDate() !== now.getDate()) start.setDate(0);\n  return start;\n}\n",
      }],
      focusPath: "src/statement.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "year-renewal",
      title: "Adding one year to 29 February overflows to 1 March",
      outcome: "match",
      scenarioId: "year-shift",
      files: [{
        path: "src/renewal.ts",
        source: "export function nextRenewal(start: Date): Date {\n  const end = new Date(start);\n  end.setUTCFullYear(end.getUTCFullYear() + 1);\n  return end;\n}\n",
      }],
      focusPath: "src/renewal.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "year-renewal-clamped",
      title: "Clamping after setUTCFullYear keeps 29 February inside February",
      outcome: "no-match",
      scenarioId: "year-shift",
      files: [{
        path: "src/renewal.ts",
        source: "export function nextRenewal(start: Date): Date {\n  const end = new Date(start);\n  const day = end.getUTCDate();\n  end.setUTCFullYear(end.getUTCFullYear() + 1);\n  if (end.getUTCDate() !== day) end.setUTCDate(0);\n  return end;\n}\n",
      }],
      focusPath: "src/renewal.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
