/** @fileoverview no-month-shift-overflow — the documentation and executable examples of `@sarj/no-month-shift-overflow`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_MONTH_SHIFT_OVERFLOW_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Keep a date that is moved by months inside the intended month.",
  rationale:
    "`setMonth` and `new Date(year, month, day)` keep the day of the month, and a day that the new month lacks runs into the next one. One month before 31 March 2026 becomes 3 March, so a statement for the last month leaves out the first three days. One month after 31 January 2026 becomes 3 March, and February is skipped. The code works on most days and fails only at the end of a month.",
  remediation:
    "Go back to the last day of the intended month when the day has changed: `const day = date.getDate(); date.setMonth(date.getMonth() - 1); if (date.getDate() !== day) date.setDate(0);`. If only the month matters, pass day 1: `date.setMonth(date.getMonth() - 1, 1)`. `subMonths` and `addMonths` from date-fns and `Temporal` do this for you. Use the UTC methods throughout if the date is read in UTC. There is no autofix because only you know whether you need the day or only the month.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Reports `setMonth` and `setUTCMonth`, and `new Date(...)` and `Date.UTC(...)` with a day from `getDate()` or `getUTCDate()`, when the month is `getMonth()` or `getUTCMonth()` plus or minus something. Constants are followed. A month from another source, such as a number field, is not reported.",
    "Not reported: a date whose day is chosen in the file with `setDate`, or with the day argument of `setMonth` or `setFullYear`. A fixed day set in the same block after the move does not count, because `date.setDate(1)` then works on the wrong month. Otherwise the rule does not check the order.",
    "Not reported: a date that visibly starts on a day every month has, such as `new Date(year, month, 1)` or `` new Date(`${month}-01`) ``, a date named after a month, unless the name starts with a word such as `last` or `next`, and a date made by a helper with a name such as `startOfMonth`.",
    "Not reported although it can overflow: a month kept in a `let`, chosen by a condition, or passed to `setFullYear`.",
    "Whole years are not reported, as `setFullYear` or as a multiple of 12 months: only 29 February moves, to 1 March.",
    "Reported even though it is right: a date that holds the first of a month but does not show it, such as a parameter called `cursor`, and a date guarded by `if (date.getDate() !== 1) return;`. Pass day 1 to make that visible.",
    "Tests, stories and generated files are excluded.",
  ],
  references: [
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Date/setMonth",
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
  ],
} as const satisfies RuleDocumentation;
