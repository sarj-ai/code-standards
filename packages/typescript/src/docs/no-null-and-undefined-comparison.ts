/** @fileoverview no-null-and-undefined-comparison — the documentation and executable examples of `@sarj/no-null-and-undefined-comparison`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_NULL_AND_UNDEFINED_COMPARISON_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use `== null` or `!= null` instead of comparing a plain identifier to both `null` and `undefined`.",
  rationale: "Comparing the same identifier strictly to `null` and `undefined` repeats the variable and adds noise where JavaScript's `== null` and `!= null` (allowed by `eqeqeq`) check both nullish values in one comparison and preserve TypeScript narrowing.",
  remediation: "Replace `x === null || x === undefined` with `x == null`, and `x !== null && x !== undefined` with `x != null`, keeping surrounding conditions in their original order.",
  category: "maintainability",
  requiresTypeInformation: false,
  autofix: "safe",
  limitations: [
    "Checks only adjacent comparisons on the same plain identifier in a `||` or `&&` chain. Member expressions (`a.b`), calls, and expressions inside `with` statements are skipped so getters, shadowed bindings, or side effects are never collapsed.",
    "Skips comparisons where `undefined` is shadowed by a local binding, and skips identifiers typed as or assigned from `document.all` (`HTMLAllCollection`, including utility wrappers, sub-interfaces, and constrained generics in type-aware mode), the only non-nullish value where `== null` is true.",
    "Autofix applies only to local value bindings with no comments inside the replaced span and balanced parentheses; undeclared globals and cross-parenthesis chains are reported without autofix.",
  ],
  examples: [
    {
      id: "loose-null-check",
      title: "Use == null and != null for nullish checks",
      outcome: "no-match",
      files: [
        {
          path: "src/format.ts",
          source: "export function formatCount(count: number | null | undefined): string {\n  if (count == null) return \"—\";\n  return String(count);\n}\n",
        },
      ],
      focusPath: "src/format.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "redundant-null-and-undefined-check",
      title: "Replace strict null and undefined checks with == null",
      outcome: "match",
      files: [
        {
          path: "src/format.ts",
          source: "export function formatCount(count: number | null | undefined): string {\n  if (count === null || count === undefined) return \"—\";\n  return String(count);\n}\n",
        },
      ],
      fixedFiles: [
        {
          path: "src/format.ts",
          source: "export function formatCount(count: number | null | undefined): string {\n  if (count == null) return \"—\";\n  return String(count);\n}\n",
        },
      ],
      focusPath: "src/format.ts",
      expectedCount: 1,
      expectedDiagnostics: [
        {
          messageId: "noNullAndUndefinedComparison",
          message: "Replace the strict `null` and `undefined` checks on `count` with `count == null`.",
          location: { line: 2, column: 7, end: { line: 2, column: 44 } },
          automaticFix: true,
          suggestions: [],
        },
      ],
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
