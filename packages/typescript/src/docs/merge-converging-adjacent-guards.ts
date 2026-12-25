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
    "Generated files are excluded. The detector checks the first pair in a token-equal run and suppresses that report if a comment falls within the pair.",
    "The fix joins the entire reported run in one edit when the parsed exits match and each break, continue or return resolves to the same target. Eligible bodies contain one exit, with or without braces; the joined guard keeps the braces if any body has them. Returns may be bare or use a closed literal expression or `undefined`, and throws may also use a direct name. Calls and other expressions that may need a different narrowed type in each branch remain manual.",
    "Comments in the run or attached to its boundary keep the report manual. Guards inside an operand and edits within the exit bodies of neighboring guards can affect which pairs are detected on the next pass, so the fix abstains when those edits would interact.",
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
            "export function select(closed: boolean, items: string[], paused: boolean) {\n  if (closed) return null;\n  if (items.length === 0) return null;\n  if (paused) return null;\n  return items[0];\n}\n",
        },
      ],
      fixedFiles: [
        {
          path: "src/select.ts",
          source:
            "export function select(closed: boolean, items: string[], paused: boolean) {\n  if (closed || items.length === 0 || paused) return null;\n  return items[0];\n}\n",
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
            "export function select(closed: boolean, items: string[], paused: boolean) {\n  if (closed || items.length === 0 || paused) return null;\n  return items[0];\n}\n",
        },
      ],
      focusPath: "src/select.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
