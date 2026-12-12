/** @fileoverview no-bool-or-state-coupled-nullable — documentation and executable examples for `@sarj/no-bool-or-state-coupled-nullable`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_BOOL_OR_STATE_COUPLED_NULLABLE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Model boolean or state-coupled nullable fields as a discriminated union.",
  rationale:
    "Flat object types that combine a boolean outcome flag (`success`, `ok`, `isError`, `isValid`) with optional or nullable payload fields (`data`, `error`, `result`), or a finite `status`/`state`/`phase` union with multiple lifecycle-specific nullable fields (`activatedAt`, `revokedAt`, `error`), allow impossible combinations such as `{ ok: true, error: 'failed' }` or `{ status: 'pending', revokedAt: new Date() }`.",
  remediation:
    "Replace the flat shape with a discriminated union (or `z.discriminatedUnion(...)` in Zod) where each variant declares only the non-nullable fields valid in that state.",
  category: "correctness",
  limitations: [
    "Inspects TypeScript `interface` declarations, object `type` aliases, and `z.object` / `z.strictObject` schemas.",
    "Exempts all-optional patch objects and types named `*Props`, `*Patch`, `*Update`, `*Filter`, `*Options`, `*Config`, `*Settings`, `*Row`, or `*Entity`.",
    "Test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "flat-boolean-outcome-shape",
      title: "Flat outcome interface permits contradictory ok and error combinations",
      outcome: "match",
      files: [
        {
          path: "src/result.ts",
          source:
            "export interface ActionResult {\n" +
            "  readonly ok: boolean;\n" +
            "  readonly data?: string;\n" +
            "  readonly error?: string;\n" +
            "}\n",
        },
      ],
      focusPath: "src/result.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "discriminated-outcome-union",
      title: "Discriminated union makes contradictory outcomes unrepresentable",
      outcome: "no-match",
      files: [
        {
          path: "src/result.ts",
          source:
            "export type ActionResult =\n" +
            "  | { readonly ok: true; readonly data: string }\n" +
            "  | { readonly ok: false; readonly error: string };\n",
        },
      ],
      focusPath: "src/result.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
