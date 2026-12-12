/** @fileoverview no-imperative-enum-subset-rejection — the documentation and executable examples of `@sarj/no-imperative-enum-subset-rejection`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_IMPERATIVE_ENUM_SUBSET_REJECTION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Narrow finite-union parameter types instead of rejecting unsupported variants at runtime.",
  rationale: "Accepting a full finite string-literal or discriminated union on a function parameter and immediately throwing on specific variants hides the supported subset from callers until runtime.",
  remediation: "Narrow the parameter type with `Exclude<Union, Rejected>` or `Extract<Union, Supported>` so unsupported calls become compile-time errors.",
  category: "correctness",
  requiresTypeInformation: true,
  limitations: [
    "Requires type information and only inspects leading throw-guard `if` statements followed by subsequent handler logic in non-test, non-generated files.",
    "Targets direct function/method parameters (including destructured object parameters) and single property accesses on them whose resolved type is a finite literal union of at least two members.",
    "Exempts open `string`/`number` boundary validation, local variables, type-predicate / assertion functions, and standalone assertion helpers without subsequent body statements.",
  ],
  examples: [
    {
      id: "runtime-variant-rejection",
      scenarioId: "enum-subset-rejection",
      title: "A function accepts the full union and throws on an unsupported variant",
      outcome: "match",
      files: [
        {
          path: "sync.ts",
          source: "type SyncMode = 'create' | 'update' | 'restore';\nexport function runSync(mode: SyncMode): string {\n  if (mode === 'restore') {\n    throw new Error('Restore is handled by a dedicated flow');\n  }\n  return `running:${mode}`;\n}",
        },
      ],
      focusPath: "sync.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "narrowed-union-parameter",
      scenarioId: "enum-subset-rejection",
      title: "The parameter type excludes the unsupported variant at compile time",
      outcome: "no-match",
      files: [
        {
          path: "sync.ts",
          source: "type SyncMode = 'create' | 'update' | 'restore';\nexport function runSync(mode: Exclude<SyncMode, 'restore'>): string {\n  return `running:${mode}`;\n}",
        },
      ],
      focusPath: "sync.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
