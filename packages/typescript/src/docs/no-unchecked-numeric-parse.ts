/** @fileoverview no-unchecked-numeric-parse — documentation and executable examples for `@sarj/no-unchecked-numeric-parse`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNCHECKED_NUMERIC_PARSE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Validate parsed numeric strings with Number.isFinite or Number.isNaN before using the result.",
  rationale:
    "`parseInt`, `Number.parseInt`, `parseFloat`, `Number.parseFloat`, and `Number` return `NaN` on malformed strings instead of throwing. Without an explicit validity check, `NaN` silently propagates through arithmetic, comparisons, database queries, and JSON serialization.",
  remediation:
    "Check the parsed number with `Number.isFinite(...)`, `Number.isNaN(...)`, or `Number.isSafeInteger(...)` (or parse through a schema) before returning or computing with it.",
  category: "correctness",
  limitations: [
    "Requires type-aware mode (`tsrs`) and checks unshadowed `parseInt`, `Number.parseInt`, `parseFloat`, `Number.parseFloat`, and `Number` calls on unbounded string types.",
    "Exempts static numeric literals, numeric literal string unions (`'0' | '1'`), numeric formatting round-trips (`Number(x.toFixed(2))`), inputs proven by positive/negated/short-circuit numeric regex guards or regex captures (`exec`, `match`, `matchAll`, `replace`, `new RegExp`), `<input type='number'>` change events, post-arithmetic or `.every`/`.filter` numeric validation, immediate schema `.parse`/`.safeParse`/`Schema.decode*` validation, and URL search parameter `.get(...)` calls owned by `@sarj/no-numeric-search-param-coercion`.",
    "Test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "unchecked-parse-int",
      title: "Unchecked parseInt lets NaN propagate when input is malformed",
      outcome: "match",
      files: [
        {
          path: "src/limit.ts",
          source:
            "export function parseLimit(raw: string | undefined): number {\n" +
            "  const limit = raw ? Number.parseInt(raw, 10) : 20;\n" +
            "  return limit;\n" +
            "}\n",
        },
      ],
      focusPath: "src/limit.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "checked-parse-int",
      title: "Validate parsed integers with Number.isSafeInteger before returning",
      outcome: "no-match",
      files: [
        {
          path: "src/limit.ts",
          source:
            "export function parseLimit(raw: string | undefined): number {\n" +
            "  if (raw === undefined) return 20;\n" +
            "  const parsed = Number.parseInt(raw, 10);\n" +
            "  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : 20;\n" +
            "}\n",
        },
      ],
      focusPath: "src/limit.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
