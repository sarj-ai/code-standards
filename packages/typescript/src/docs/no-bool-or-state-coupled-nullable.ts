/** @fileoverview no-bool-or-state-coupled-nullable — documentation and executable examples for `@sarj/no-bool-or-state-coupled-nullable`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_BOOL_OR_STATE_COUPLED_NULLABLE_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Model boolean or state-coupled nullable fields as a discriminated union.",
  rationale:
    "Flat object types that combine a boolean outcome flag (`success`, `ok`, `isError`, `isValid`) with optional or nullable payload fields (`data`, `error`, `result`), or a finite `status`/`state`/`phase` union with multiple lifecycle-specific nullable fields (`activatedAt`, `revokedAt`, `error`), allow impossible combinations such as `{ ok: true, error: 'failed' }` or `{ status: 'pending', revokedAt: new Date() }`.",
  remediation:
    "Replace the flat shape with a discriminated union (or `z.discriminatedUnion(...)` in Zod) where each variant declares only the non-nullable fields valid in that state. A schema for data from another system must still accept everything the sender sends: keep a field `.optional()` inside its variant when the sender may omit it, or `.nullish()` when it may also be null, and normalize after parsing. Requiring `error` in the failure variant turns a clear rejection without details into a parse failure, so the caller no longer knows the outcome.",
  category: "correctness",
  limitations: [
    "Inspects TypeScript `interface` declarations, object `type` aliases, and `z.object` / `z.strictObject` / `z.looseObject` schemas.",
    "An unnamed object type is inspected only in a function's own return type, including inside `Promise`, `Readonly`, arrays and unions, or as the type argument of React's `useState`. Parameter and property annotations are not inspected, because they often list only the fields read from another object such as a query result.",
    "A Zod state field is finite when it is written inline as `z.enum([...])` or a `z.union` of string `z.literal`s, or names a top-level `const` in the same file bound to one of those schemas. Imported or computed Zod schemas are not resolved.",
    "With type services enabled, an interface, type-alias or inspected unnamed state field whose declared type is a named reference is resolved to a finite string-literal or enum union; type services are requested only for files that have such a candidate.",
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
      id: "flat-inline-return-shape",
      scenarioId: "inline-return",
      title: "Unnamed return type lets a failed deletion omit its reason",
      outcome: "match",
      files: [
        {
          path: "src/delete-customer.ts",
          source:
            "export async function deleteCustomer(id: string): Promise<{ success: boolean; message?: string }> {\n" +
            '  return id === "" ? { success: false, message: "Missing id" } : { success: true };\n' +
            "}\n",
        },
      ],
      focusPath: "src/delete-customer.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "discriminated-inline-return-shape",
      scenarioId: "inline-return",
      title: "Each outcome of the return type carries only its own fields",
      outcome: "no-match",
      files: [
        {
          path: "src/delete-customer.ts",
          source:
            "export async function deleteCustomer(\n" +
            "  id: string,\n" +
            "): Promise<{ success: true } | { success: false; message: string }> {\n" +
            '  return id === "" ? { success: false, message: "Missing id" } : { success: true };\n' +
            "}\n",
        },
      ],
      focusPath: "src/delete-customer.ts",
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
    {
      id: "flat-wire-response-schema",
      scenarioId: "wire-response",
      title: "Flat response schema lets an accepted message carry an error",
      outcome: "match",
      files: [
        {
          path: "src/send-report.ts",
          source:
            'import { z } from "zod";\n' +
            "export const SendResponseSchema = z.object({\n" +
            "  ok: z.boolean(),\n" +
            "  ts: z.string().optional(),\n" +
            "  error: z.string().optional(),\n" +
            "});\n",
        },
      ],
      focusPath: "src/send-report.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "normalized-wire-response",
      scenarioId: "wire-response",
      title: "The schema still accepts a rejection without details, and the code names each outcome",
      outcome: "no-match",
      files: [
        {
          path: "src/send-report.ts",
          source:
            'import { z } from "zod";\n' +
            'export const SendResponseSchema = z.discriminatedUnion("ok", [\n' +
            "  z.object({ ok: z.literal(true), ts: z.string().optional() }),\n" +
            "  z.object({ ok: z.literal(false), error: z.string().optional() }),\n" +
            "]);\n" +
            "export type Delivery =\n" +
            '  | { readonly kind: "sent"; readonly ts: string }\n' +
            '  | { readonly kind: "unconfirmed" }\n' +
            '  | { readonly kind: "rejected"; readonly error: string | undefined };\n' +
            "export function toDelivery(response: z.infer<typeof SendResponseSchema>): Delivery {\n" +
            '  if (!response.ok) return { kind: "rejected", error: response.error };\n' +
            '  return response.ts ? { kind: "sent", ts: response.ts } : { kind: "unconfirmed" };\n' +
            "}\n",
        },
      ],
      focusPath: "src/send-report.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
