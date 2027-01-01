/** @fileoverview no-identical-conditional-branches — the documentation and executable examples of `@sarj/no-identical-conditional-branches`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_IDENTICAL_CONDITIONAL_BRANCHES_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not write a condition that has the same result either way.",
  rationale:
    "`isUrgent ? \"red\" : \"red\"` gives one value whatever the condition is. So does `state === \"open\" ? \"open\" : state`, which is `state`. Either a value is wrong, often after a copy, or the condition is left over and misleads the reader.",
  remediation: "Correct the value that should differ, or keep the value and remove the condition.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Branches are compared token by token, so spacing between tokens does not matter, while different quotes, comments or parentheses inside a branch make them differ.",
    "Equal results that use a tested value, or one declared together with it or from it, as an argument of a call or as the object of its method are accepted, as in `isText(value) ? show(value) : show(value)`. TypeScript can need them to choose an overload.",
    "TypeScript can also need equal results that calculate with a narrowed value or build an object, array or element from it, as in `typeof value === \"string\" ? [value] : [value]`. Those are reported; keep them with a disable comment that says so.",
    "In `x === \"a\" ? \"a\" : x` only a variable or property is read as `x`, and only a literal or `undefined` as `\"a\"`. `x === 0 ? 0 : x` is accepted, because it turns `-0` into `0`. A property is taken to give the same value twice. The conditional can have the wider type `string`; annotate the variable if later code needs that.",
    "Returns are not compared. `if (claim === \"water\") return photos; return photos;` mostly names the last case before a default on purpose, so a wrong value copied there is not found.",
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
    {
      id: "tested-value",
      title: "Do not test for a value only to give it back",
      outcome: "match",
      files: [{ path: "src/outcome.ts", source: 'export const outcomeCode = (outcome: string) => (outcome === "no_answer" ? "no_answer" : outcome);\n' }],
      focusPath: "src/outcome.ts",
      expectedCount: 1,
      public: true,
      scenarioId: "tested-value",
    },
    {
      id: "value-alone",
      title: "Use the value alone",
      outcome: "no-match",
      files: [{ path: "src/outcome.ts", source: 'export const outcomeCode = (outcome: string) => outcome;\n' }],
      focusPath: "src/outcome.ts",
      expectedCount: 0,
      public: true,
      scenarioId: "tested-value",
    },
  ],
} as const satisfies RuleDocumentation;
