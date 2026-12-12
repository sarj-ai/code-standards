/** @fileoverview require-exhaustive-union-switch — the documentation and executable examples of `@sarj/require-exhaustive-union-switch`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_EXHAUSTIVE_UNION_SWITCH_DOCUMENTATION = {
  defaultLevel: "warning",
  requiresTypeInformation: true,
  summary:
    "Require finite union switches to handle exhaustiveness with a never witness instead of omitting default or using an undocumented fallback.",
  rationale:
    "A switch over a closed union that omits `default` silently falls through on unexpected runtime values, and an undocumented fallback `default` hides exhaustiveness gaps when new variants are added.",
  remediation:
    "Add `default: return assertNever(value);` (or a `never` witness such as `void (value satisfies never)`) for exhaustive switches, or add a comment explaining why a runtime fallback default is intentional.",
  category: "correctness",
  limitations: [
    "Requires tsrs type information and applies only to finite union discriminants with at least two non-boolean singleton constituents (string/number/enum/symbol/null/undefined literals).",
    "Empty `default:` clauses are owned by `@sarj/require-assert-never`; open types such as `string` or `number` are excluded.",
  ],
  examples: [
    {
      id: "rejects-union-switch-without-default",
      title: "Do not omit default in a finite union switch",
      outcome: "match",
      files: [
        {
          path: "src/status.ts",
          source:
            'export function label(status: "open" | "closed"): string {\n  switch (status) {\n    case "open":\n      return "Open";\n    case "closed":\n      return "Closed";\n  }\n}\n',
        },
      ],
      focusPath: "src/status.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-exhaustive-default-with-assert-never",
      title: "Guard finite union switches with assertNever",
      outcome: "no-match",
      files: [
        {
          path: "src/status.ts",
          source:
            'function assertNever(value: never): never {\n  throw new Error(`Unexpected status: ${String(value)}`);\n}\nexport function label(status: "open" | "closed"): string {\n  switch (status) {\n    case "open":\n      return "Open";\n    case "closed":\n      return "Closed";\n    default:\n      return assertNever(status);\n  }\n}\n',
        },
      ],
      focusPath: "src/status.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
