/** @fileoverview require-assert-never — the documentation and executable examples of `@sarj/require-assert-never`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_ASSERT_NEVER_DOCUMENTATION = {
  summary:
    "Require a never witness in empty or unreachable fallback switch defaults so discriminated unions remain exhaustive at compile time.",
  rationale:
    "An empty default or a silent fallback return on an already-exhaustive switch silently accepts new union members instead of making the compiler identify the missing case.",
  remediation:
    "Use `void (value satisfies never)` or a helper accepting `never`, preserving any intended runtime fallback. If the switch expression is a function call, capture its result once in a local variable, switch on that variable, and use it for the never witness.",
  category: "correctness",
  autofix: "safe",
  limitations: [
    "Requires type information and singleton case values covering the current union. A helper must accept or return `never` (or use `satisfies never` / `: never`) to establish compile-time exhaustiveness. Review the desired runtime behavior for unexpected external values.",
    "The rule skips defaults with a preceding case unless it can prove that the case exits before reaching the default.",
    "Unique-symbol alternatives are compared by native compiler type identity. Distinct symbols can share the same printed type name; a handled symbol or its typed alias covers only that identity. Unavailable literal names do not establish coverage.",
    "Automatic fixes apply only to empty or break defaults and add `void (parameter satisfies never)`, which only reads the existing parameter at runtime and introduces no helper dependency when the exported function is serialized on its own. Silent fallback returns require manual remediation.",
  ],
  examples: [
    {
      id: "assert-never-default",
      title: "Make the default exhaustive",
      outcome: "no-match",
      files: [
        {
          path: "src/render.ts",
          source:
            "function assertNever(value: never): never { throw new Error(`Unexpected kind: ${String(value)}`); }\ndeclare const kind: 'a' | 'b';\nswitch (kind) { case 'a': break; case 'b': break; default: assertNever(kind); }",
        },
      ],
      focusPath: "src/render.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "empty-default",
      title: "Do not leave an exhaustive default empty",
      outcome: "match",
      files: [
        {
          path: "src/render.ts",
          source:
            "declare const kind: 'a' | 'b';\nswitch (kind) { case 'a': break; case 'b': break; default: }",
        },
      ],
      focusPath: "src/render.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "silent-fallback-default",
      scenarioId: "silent-fallback",
      title: "Do not silently return a fallback when every union member is already handled",
      outcome: "match",
      files: [
        {
          path: "src/render.ts",
          source:
            "export function label(kind: 'a' | 'b'): string { switch (kind) { case 'a': return 'A'; case 'b': return 'B'; default: return 'other'; } }",
        },
      ],
      focusPath: "src/render.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "silent-fallback-witness",
      scenarioId: "silent-fallback",
      title: "Keep a never witness before any runtime fallback return",
      outcome: "no-match",
      files: [
        {
          path: "src/render.ts",
          source:
            "export function label(kind: 'a' | 'b'): string { switch (kind) { case 'a': return 'A'; case 'b': return 'B'; default: void (kind satisfies never); return 'other'; } }",
        },
      ],
      focusPath: "src/render.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "safe-autofix",
      title: "Keep the never witness local to the dispatcher",
      outcome: "match",
      files: [
        {
          path: "src/render.ts",
          source:
            "export function render(kind: 'a' | 'b'): number { switch (kind) { case 'a': return 1; case 'b': return 2; default: break; } return 0; }",
        },
      ],
      fixedFiles: [
        {
          path: "src/render.ts",
          source:
            "export function render(kind: 'a' | 'b'): number { switch (kind) { case 'a': return 1; case 'b': return 2; default: void (kind satisfies never); break; } return 0; }",
        },
      ],
      focusPath: "src/render.ts",
      expectedCount: 1,
    },
  ],
} as const satisfies RuleDocumentation;
