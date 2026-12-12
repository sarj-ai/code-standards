/** @fileoverview no-missing-money-as-zero — documentation and executable examples for `@sarj/no-missing-money-as-zero`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_MISSING_MONEY_AS_ZERO_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Branch on a missing monetary value instead of coalescing it to zero.",
  rationale:
    "Coalescing a nullable or optional monetary field (`costUsd ?? 0`, `price ?? 0`, `usage?.cost?.total ?? 0`) turns an unreported or missing figure into a measured zero, silently understating totals, deltas, and financial checks.",
  remediation:
    "Branch explicitly on `value === null || value === undefined` to skip, surface an unknown/unpriced state, or reject the calculation rather than substituting `0`.",
  category: "correctness",
  limitations: [
    "Reports `expr ?? 0` and `expr || 0` where `expr` is an identifier or member chain with a monetary name (`cost`, `price`, `amount`, `balance`, `fee`, `cents`, `revenue`, `spend`, `budget`, `subtotal`, `tax`, `discount`, `credit`, currency codes) or an aggregate child (`total`, `value`, `net`, `gross`) of a monetary parent.",
    "Exempts non-money counters, layout/UI units, and non-numeric types when type information is available.",
    "Test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "coalesced-cost-as-zero",
      title: "Coalescing missing costUsd to zero treats unreported cost as free",
      outcome: "match",
      files: [
        {
          path: "src/billing.ts",
          source:
            "export function sumCost(lines: readonly { readonly costUsd: number | null }[]): number {\n" +
            "  return lines.reduce((sum, line) => sum + (line.costUsd ?? 0), 0);\n" +
            "}\n",
        },
      ],
      focusPath: "src/billing.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "explicit-missing-cost-branch",
      title: "Handle missing cost explicitly instead of substituting zero",
      outcome: "no-match",
      files: [
        {
          path: "src/billing.ts",
          source:
            "export function sumCost(lines: readonly { readonly costUsd: number | null }[]): number | null {\n" +
            "  let total = 0;\n" +
            "  for (const line of lines) {\n" +
            "    if (line.costUsd === null) return null;\n" +
            "    total += line.costUsd;\n" +
            "  }\n" +
            "  return total;\n" +
            "}\n",
        },
      ],
      focusPath: "src/billing.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
