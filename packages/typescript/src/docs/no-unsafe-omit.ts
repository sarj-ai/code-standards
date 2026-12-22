/** @fileoverview no-unsafe-omit — the documentation and executable examples of `@sarj/no-unsafe-omit`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNSAFE_OMIT_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Ensure every key omitted by Omit or excluded by Exclude exists in the target contract.",
  rationale: "Built-in `Omit<T, K>` accepts any property key (`keyof any`), and `Exclude<U, V>` accepts any type `V` even when nothing in `U` matches it. Misspelled or stale renamed keys silently become no-ops and preserve fields or variants you intended to remove.",
  remediation: "Correct the omitted key or excluded variant to match a real member of the target contract, or remove the dead key.",
  category: "correctness",
  requiresTypeInformation: true,
  limitations: [
    "Requires type information and only inspects references to TypeScript's built-in `Omit<T, K>` and `Exclude<U, V>` utility types.",
    "Skips generic type parameters, conditional/indexed types, `any`/`unknown`, and target types with matching index signatures.",
    "Skips `Exclude` operands and mapped `Omit` targets that mention a type parameter, because the match may depend on the type argument.",
    "Skips `null` and `undefined` constituents in `Exclude<U, V>` so defensive null-stripping wrappers remain valid.",
  ],
  examples: [
    {
      id: "typo-omit-key",
      scenarioId: "unsafe-omit",
      title: "Built-in Omit silently accepts a misspelled key",
      outcome: "match",
      files: [
        {
          path: "params.ts",
          source: "interface QueryParams { readonly cursor: string; readonly limit: number; }\nexport type FirstPageParams = Omit<QueryParams, 'curser'>;",
        },
      ],
      focusPath: "params.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "valid-omit-key",
      scenarioId: "unsafe-omit",
      title: "Omit references an existing property key",
      outcome: "no-match",
      files: [
        {
          path: "params.ts",
          source: "interface QueryParams { readonly cursor: string; readonly limit: number; }\nexport type FirstPageParams = Omit<QueryParams, 'cursor'>;",
        },
      ],
      focusPath: "params.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
