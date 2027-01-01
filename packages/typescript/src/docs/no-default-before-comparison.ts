/** @fileoverview no-default-before-comparison — the documentation and executable examples of `@sarj/no-default-before-comparison`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_DEFAULT_BEFORE_COMPARISON_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not add a default that cannot change a comparison.",
  rationale:
    "`(changes ?? 0) === 1` has the same answer as `changes === 1`, because 0 is not 1. The default suggests that a missing value matters here, so readers look for a case that doesn't exist. `(endedAt ?? null) === null` is a longer way to write `endedAt == null`, which already covers both null and undefined.",
  remediation:
    "Compare the value itself. Write `value == null` or `value != null` to ask whether it is missing, and `value === 1` to ask whether it is one fixed value. If a missing value should count as a match, the default is wrong: use the value that you compare with.",
  category: "maintainability",
  autofix: "safe",
  requiresTypeInformation: false,
  limitations: [
    "Only empty defaults after `??` are reported: null, undefined, false, `\"\"` and zero, also as `0n` or an empty template. A named default, such as `(init.method ?? \"GET\") === \"PUT\"`, says what a missing value means, so it is left alone even where the answer doesn't depend on it.",
    "The compared value must be a string, a number, a boolean, a bigint, null, undefined or a template without expressions. Names and calls are not followed.",
    "A default that equals the compared value, such as `(name ?? \"\") === \"\"`, decides the answer and is accepted. So is a comparison that always has the same answer, such as `(x ?? null) === undefined`.",
    "The fix never changes the result, but TypeScript then narrows the value and the objects that it is read from. Later code that handles a missing or different value could become an error. So there is no fix when the same function later contains the same expression, or uses such an object with `?.`, `??`, `!`, `=` or a comparison, or when the value is a plain name in a function without a return type, because TypeScript could infer a type predicate from it. The value under another spelling, such as `const { job } = task` after `task.job`, is not recognized, so type check after the fix.",
    "A comparison that contains a comment or a type assertion around one of its parts is also reported without a fix.",
    "`document.all` is the only value for which `(x ?? null) === null` and `x == null` differ. The rule doesn't look for it.",
  ],
  examples: [
    {
      id: "default-before-null-check",
      scenarioId: "missing-value",
      title: "Do not turn a missing value into null to compare it with null",
      outcome: "match",
      files: [{
        path: "src/calls.ts",
        source: "interface Call {\n  readonly endedAt?: string | null;\n}\n\nexport const isActive = (call: Call) => (call.endedAt ?? null) === null;\n",
      }],
      fixedFiles: [{
        path: "src/calls.ts",
        source: "interface Call {\n  readonly endedAt?: string | null;\n}\n\nexport const isActive = (call: Call) => call.endedAt == null;\n",
      }],
      focusPath: "src/calls.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "loose-null-check",
      scenarioId: "missing-value",
      title: "Use `== null` for null and undefined",
      outcome: "no-match",
      files: [{
        path: "src/calls.ts",
        source: "interface Call {\n  readonly endedAt?: string | null;\n}\n\nexport const isActive = (call: Call) => call.endedAt == null;\n",
      }],
      focusPath: "src/calls.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "default-that-never-matches",
      scenarioId: "fixed-value",
      title: "Do not add a default that never matches",
      outcome: "match",
      files: [{
        path: "src/claim.ts",
        source: "interface Result {\n  readonly changes?: number;\n}\n\nexport const isClaimed = (result: Result) => (result.changes ?? 0) === 1;\n",
      }],
      fixedFiles: [{
        path: "src/claim.ts",
        source: "interface Result {\n  readonly changes?: number;\n}\n\nexport const isClaimed = (result: Result) => result.changes === 1;\n",
      }],
      focusPath: "src/claim.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "default-that-matches",
      scenarioId: "fixed-value",
      title: "Keep a default that equals the compared value",
      outcome: "no-match",
      files: [{
        path: "src/claim.ts",
        source: "interface Result {\n  readonly changes?: number;\n}\n\nexport const isUnchanged = (result: Result) => (result.changes ?? 0) === 0;\n",
      }],
      focusPath: "src/claim.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
