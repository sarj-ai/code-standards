/** @fileoverview no-rounding-after-unit-choice — the documentation and executable examples of `@sarj/no-rounding-after-unit-choice`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_ROUNDING_AFTER_UNIT_CHOICE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not round a number after its unit was chosen or split off.",
  rationale:
    "`Math.floor(seconds / 60)` beside `Math.round(seconds % 60)` shows 119.6 seconds as `1:60`, because the rest is rounded up to a full minute that the minutes no longer count. In the same way `if (ms < 60_000) return (ms / 1000).toFixed(1) + \" s\"` shows 59,960 ms as `60.0 s`, and a count of 999,950 as `1000.0K`.",
  remediation:
    "For a split, round to the smallest unit you show, then work only with the rounded number. For minutes and seconds, write `const total = Math.round(seconds);` and then `Math.floor(total / 60)` and `total % 60`. For hours and minutes, write `const minutes = Math.round(seconds / 60);` and split that by 60. For a choice of unit, compare the rounded number: `Math.round(ms / 100) < 600`. If the bigger unit is rounded as well, as in `(ms / 60_000).toFixed(1)`, give it the original number, because rounding twice turns 1.049 minutes into 1.1. If it is cut with `Math.floor` or `%`, give it the rounded number, or 59.6 seconds become `0 min 59 s`. For large counts let `new Intl.NumberFormat(locale, { notation: \"compact\", maximumFractionDigits: 1 })` choose the unit: in English it shows 999,950 as `1M`. It changes other output too: `1M` instead of `1.0M`, 999.95 becomes `1K`, and some languages do not shorten thousands (German shows `999.950`).",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "A split is `Math.floor(x / n)`, `Math.trunc(x / n)` or `x / n | 0` in the same function as `Math.round`, `Math.ceil` or `toFixed` on `x % n`, also when the rest is divided again, as in `Math.round((seconds % 3600) / 60)`. A rest written as `x - minutes * 60` is not found.",
    "A choice is `x < limit` or `x >= limit` in an `if` or a conditional, where the limit is 24, 60, 1000 or 1024 of the unit that is rounded, also for `Math.abs(x)`. Both sides must show the number, and the smaller side must have a text with letters, which is taken for its unit. Class names and names such as `row.ms` count as text too. A text repeated on the bigger side is taken for a currency from 1000 up, but not for 24 and 60. Silent when both sides contain the same rounding. `<=`, `>` and conditions joined with `&&` or `||` are not followed. Plain numbers such as `1000` beside `1.0k` are left alone.",
    "Only `Math.round`, `Math.ceil` and `toFixed` count as rounding, and only where the unit is chosen: text rounded before the condition, `toPrecision` and `toLocaleString` are not found. `Math.floor` and `Math.trunc` never reach the next unit and are right.",
    "Silent when the number was already rounded at least as coarsely under a name, by assignment or as a default: by `Math.round`, `Math.ceil`, `Math.floor` or `Math.trunc`, or by `toFixed`, also inside `Number(…)` or after a sign. Other whole numbers, such as a `length`, are not recognized.",
    "Silent when the code corrects a full unit: `Math.min(59, …)` directly around the rounding, or a name for the rounded number that is compared with the full unit or one less, as in `if (rest === 60)` or `rest > 59`. Other corrections are not recognized, and neither is a rounded rest that is added to the floored part again, or a bigger side in another measure, such as `px` and `rem`.",
    "The rule can't see what a caller passes. Where the number itself is rounded, as in `Math.round(seconds % 60)`, the output is wrong for fractions only. If every caller passes whole numbers, the rounding is not needed, and removing it also resolves the finding.",
    "There is no fix. Rounding first needs a new name, and it moves the limit to the next unit, which the author should see.",
  ],
  examples: [
    {
      id: "rest-rounded-after-split",
      title: "Round the total before you split it",
      outcome: "match",
      scenarioId: "split",
      files: [{ path: "src/clock.ts", source: 'export function clock(seconds: number): string {\n  const minutes = Math.floor(seconds / 60);\n  const rest = Math.round(seconds % 60);\n  return `${minutes}:${String(rest).padStart(2, "0")}`;\n}\n' }],
      focusPath: "src/clock.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "total-rounded-before-split",
      title: "Split the rounded total",
      outcome: "no-match",
      scenarioId: "split",
      files: [{ path: "src/clock.ts", source: 'export function clock(seconds: number): string {\n  const total = Math.round(seconds);\n  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;\n}\n' }],
      focusPath: "src/clock.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unit-chosen-before-rounding",
      title: "Choose the unit by the rounded number",
      outcome: "match",
      scenarioId: "threshold",
      files: [{ path: "src/took.ts", source: "export function took(ms: number): string {\n  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;\n  return `${(ms / 60_000).toFixed(1)} min`;\n}\n" }],
      focusPath: "src/took.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "unit-chosen-after-rounding",
      title: "Choose the unit by the rounded number",
      outcome: "no-match",
      scenarioId: "threshold",
      files: [{ path: "src/took.ts", source: "export function took(ms: number): string {\n  const tenths = Math.round(ms / 100);\n  if (tenths < 600) return `${(tenths / 10).toFixed(1)} s`;\n  return `${(ms / 60_000).toFixed(1)} min`;\n}\n" }],
      focusPath: "src/took.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
