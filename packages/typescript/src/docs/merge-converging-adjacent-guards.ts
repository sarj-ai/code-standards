/** @fileoverview merge-converging-adjacent-guards — the documentation and executable examples of `@sarj/merge-converging-adjacent-guards`. */

import type { RuleDocumentation } from "../documentation.js";

export const MERGE_CONVERGING_ADJACENT_GUARDS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Adjacent if statements end in the same exit.",
  rationale:
    "Back-to-back guards that run the same exiting body are one decision split across branches; each copy must be kept in sync without changing behavior.",
  remediation: "Join the conditions with `||` in their original order under one guard.",
  category: "maintainability",
  autofix: "safe",
  limitations: [
    "Only sibling if statements without else branches whose bodies have identical tokens and end in return, throw, continue or break are compared.",
    "Guards with comments anywhere in the run and generated files are excluded. A run of three or more guards reports once; each fix pass joins one more guard.",
  ],
  examples: [
    {
      id: "repeated-guard-exit",
      title: "Adjacent guards return the same value",
      outcome: "match",
      files: [
        {
          path: "src/select.ts",
          source:
            "export function select(closed: boolean, items: string[]) {\n  if (closed) return null;\n  if (items.length === 0) return null;\n  return items[0];\n}\n",
        },
      ],
      fixedFiles: [
        {
          path: "src/select.ts",
          source:
            "export function select(closed: boolean, items: string[]) {\n  if (closed || items.length === 0) return null;\n  return items[0];\n}\n",
        },
      ],
      focusPath: "src/select.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "one-guard",
      title: "One guard owns the shared exit",
      outcome: "no-match",
      files: [
        {
          path: "src/select.ts",
          source:
            "export function select(closed: boolean, items: string[]) {\n  if (closed || items.length === 0) return null;\n  return items[0];\n}\n",
        },
      ],
      focusPath: "src/select.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
