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
    "Inspects TypeScript `interface` declarations, object `type` aliases, and `z.object` / `z.strictObject` / `z.looseObject` schemas.",
    "A Zod state field is finite when it is written inline as `z.enum([...])` or a `z.union` of string `z.literal`s, or names a top-level `const` in the same file bound to one of those schemas. Imported or computed Zod schemas are not resolved.",
    "With type services enabled, an interface or type-alias state field whose declared type is a named reference is resolved to a finite string-literal or enum union; type services are requested only for files that have such a candidate.",
    "A property typed exactly `never` or `undefined` (for example `error?: never`) declares that the field is absent, as in one variant of an exclusive union, and is not counted as a payload or lifecycle field.",
    "Exempts all-optional patch objects and types named `*Props`, `*Patch`, `*Update`, `*Filter(s)`, `*QueryParams`, `*SearchParams`, `*Options`, `*Config`, `*Settings`, `*Draft`, `*FormValues`, `*FormData`, `*Row`, or `*Entity`.",
    "Test files, generated files, and files over 200,000 characters are excluded.",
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
    {
      id: "flat-zod-lifecycle-schema",
      scenarioId: "zod-lifecycle",
      title: "Flat Zod schema lets a pending credential carry a revocation time",
      outcome: "match",
      files: [
        {
          path: "src/credential.ts",
          source:
            'import { z } from "zod";\n' +
            'const CredentialStatus = z.enum(["pending", "active", "revoked"]);\n' +
            "export const Credential = z.object({\n" +
            "  status: CredentialStatus,\n" +
            "  activatedAt: z.string().nullable(),\n" +
            "  revokedAt: z.string().nullable(),\n" +
            "});\n",
        },
      ],
      focusPath: "src/credential.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "zod-discriminated-lifecycle-schema",
      scenarioId: "zod-lifecycle",
      title: "Zod discriminated union gives each status only its own timestamps",
      outcome: "no-match",
      files: [
        {
          path: "src/credential.ts",
          source:
            'import { z } from "zod";\n' +
            'export const Credential = z.discriminatedUnion("status", [\n' +
            '  z.object({ status: z.literal("pending") }),\n' +
            '  z.object({ status: z.literal("active"), activatedAt: z.string() }),\n' +
            '  z.object({ status: z.literal("revoked"), activatedAt: z.string(), revokedAt: z.string() }),\n' +
            "]);\n",
        },
      ],
      focusPath: "src/credential.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
