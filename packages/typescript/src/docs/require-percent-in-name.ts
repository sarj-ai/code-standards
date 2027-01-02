/** @fileoverview require-percent-in-name — the documentation and executable examples of `@sarj/require-percent-in-name`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_PERCENT_IN_NAME_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Say in the name of a rate or a share that it counts percent.",
  rationale: "Code uses names such as `successRate` and `share` for a fraction such as 0.9 and for a percentage such as 90. Whoever takes one for the other shows 0.9% or 9,000% instead of 90%, and the type `number` fits both.",
  remediation: "Name it `successRatePercent`, or `errorPercent` when the name stays clear. Or keep the fraction under the short name and let `Intl.NumberFormat` with `style: \"percent\"` print it. If other programs already use the key, keep it and write `// 0 to 100` beside it.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Reports a variable, an object key and a named function whose value is one unknown number divided by another, times 100. Rounding, limits, a fallback such as `0`, `toFixed` and a remainder such as `100 - missed` are seen through, and so is the detour of `Math.round(x * 1000) / 10`. A constant counts when its number is in this file or its name is `PERCENT` or `HUNDRED`.",
    "Checks names that end in accuracy, completeness, confidence, coverage, fraction, likelihood, occupancy, portion, probability, progress, proportion, rate, ratio, share or utilization, also before `Of`. A name such as `score` or `width` is skipped, because nobody expects a fraction there. Names with pct, percent, bps, cents, exchange, unit, sample or a period such as hourly or monthly are skipped. An amount of money per unit under another name, turned into cents, is reported by mistake.",
    "Silent when a comment or a string in the declaration, a comment above it or above its group of constants, or a comment on a type member of the same name in the file says percent, `%` or `0 to 100`. For a function only its head and the returned expression count. Also silent when the type is a name such as `Percent`, and when every use of a variable that is not exported prints a percent sign after it, as in `${share}%` or `share + \"%\"`.",
    "Keys in snake_case or quotes, keys beside one in snake_case, class fields, assignments to an existing variable, `fraction * 100` with a fraction computed elsewhere, and a percent name that holds a fraction are not checked. A camelCase key that another program chose is still reported. Tests and generated files are skipped.",
  ],
  examples: [
    {
      id: "rate-hides-percent",
      scenarioId: "rate",
      title: "The same word for two scales",
      outcome: "match",
      files: [{
        path: "src/calls.ts",
        source: `export function answerRate(answered: number, total: number) {
  return Math.round((answered / total) * 100);
}`,
      }],
      focusPath: "src/calls.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "rate-names-percent",
      scenarioId: "rate",
      title: "The name says that it counts percent",
      outcome: "no-match",
      files: [{
        path: "src/calls.ts",
        source: `export function answerRatePercent(answered: number, total: number) {
  return Math.round((answered / total) * 100);
}`,
      }],
      focusPath: "src/calls.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
