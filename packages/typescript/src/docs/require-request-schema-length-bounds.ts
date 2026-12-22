/** @fileoverview require-request-schema-length-bounds — the documentation and executable examples of `@sarj/require-request-schema-length-bounds`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_REQUEST_SCHEMA_LENGTH_BOUNDS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Require explicit max() or length() bounds on string and array fields in inbound request schemas.",
  rationale:
    "Unbounded `z.string()` and `z.array()` fields on inbound request schemas allow oversized payloads to bypass boundary validation, causing memory spikes, database errors, or downstream fanout amplification.",
  remediation:
    "Add `.max(...)` or `.length(...)` to inbound string and array fields, or replace raw strings with fixed-format schemas such as `z.uuid()`, `z.email()`, `z.enum(...)`, or a named branded ID schema.",
  category: "security",
  runtimeImports: ["zod"],
  limitations: [
    "Scoped to named Zod object schemas matching `*RequestSchema`, `*InputSchema`, `*BodySchema`, `*QuerySchema`, or `*ParamsSchema` (including chained `.refine()`, `.strict()`, `.meta()`, and `.extend()` schemas, while excluding outbound, error, failure, receipt, webhook, and event schemas as well as `z.looseObject()` / `.loose()` schemas on name-only matches).",
    "Also inspects explicit boundary schemas passed to `zValidator(...)`, OpenAPI `request` blocks, and inline or local module-level schemas (including `z.discriminatedUnion(...)` and `z.union(...)`) parsed from inbound handler or action input in `route.ts` or `'use server'` files, excluding `catch` blocks and upstream responses.",
    "Checks `z.array(...)` elements recursively (including bounded arrays of unbounded strings and nested arrays) as well as `z.optional(...)`, `z.nullable(...)`, `z.nullish(...)`, and `z.readonly(...)` wrappers.",
    "A field that names a `const` string or array schema declared earlier in the same file is checked against that declaration. Imported schemas and named object schemas used as fields are not followed.",
    "Fixed-format string schemas (`z.uuid()`, `z.ulid()`, `z.email()`, `z.iso.*`, `z.enum(...)`, `z.literal(...)`), regex/piped/refined/transformed/branded schemas, test files, and generated files are excluded.",
  ],
  examples: [
    {
      id: "request-schema-bounds-before",
      scenarioId: "request-schema-bounds",
      title: "Inbound request schema accepts unbounded strings and arrays",
      outcome: "match",
      files: [
        {
          path: "src/schema.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const CreateProjectRequestSchema = z.strictObject({ name: z.string().min(1), tags: z.array(z.string().max(32)) });\n",
        },
      ],
      focusPath: "src/schema.ts",
      expectedCount: 2,
      public: true,
    },
    {
      id: "request-schema-bounds-after",
      scenarioId: "request-schema-bounds",
      title: "Inbound request schema bounds string and array lengths",
      outcome: "no-match",
      files: [
        {
          path: "src/schema.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const CreateProjectRequestSchema = z.strictObject({ name: z.string().min(1).max(120), tags: z.array(z.string().max(32)).max(20) });\n",
        },
      ],
      focusPath: "src/schema.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
