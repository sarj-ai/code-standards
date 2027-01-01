/** @fileoverview no-identical-conditional-branches — the documentation and executable examples of `@sarj/no-identical-conditional-branches`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_IDENTICAL_CONDITIONAL_BRANCHES_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not write a conditional expression whose two branches are the same.",
  rationale:
    "`isUrgent ? \"red\" : \"red\"` gives one value whatever the condition is. Either a branch is wrong, often after a copy, or the condition is left over and misleads the reader.",
  remediation: "Correct the branch that should differ, or keep the value and remove the condition.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Branches are compared token by token, so spacing between tokens does not matter, while different quotes, comments or parentheses inside a branch make them differ.",
    "Branches that pass a tested value, or one declared together with it or from it, to a call are accepted, as in `isText(value) ? show(value) : show(value)`. TypeScript can need them to choose an overload.",
    "TypeScript can also need equal branches that build an object, array or element from a narrowed value, as in `typeof value === \"string\" ? [value] : [value]`. Those are reported; keep them with a disable comment that says so.",
    "There is no fix: only the author knows whether a branch is wrong or the condition is not needed.",
  ],
  examples: [
    {
      id: "same-branches",
      title: "Do not choose between equal values",
      outcome: "match",
      files: [{ path: "src/badge-color.ts", source: 'export const badgeColor = (isUrgent: boolean) => (isUrgent ? "red" : "red");\n' }],
      focusPath: "src/badge-color.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "different-branches",
      title: "Choose between different values",
      outcome: "no-match",
      files: [{ path: "src/badge-color.ts", source: 'export const badgeColor = (isUrgent: boolean) => (isUrgent ? "red" : "gray");\n' }],
      focusPath: "src/badge-color.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
