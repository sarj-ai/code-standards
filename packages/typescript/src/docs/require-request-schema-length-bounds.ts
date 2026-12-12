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
    "Scoped to Zod object schemas named `*RequestSchema`, `*InputSchema`, `*PayloadSchema`, `*BodySchema`, `*QuerySchema`, `*CommandSchema`, or `*ParamsSchema` (excluding outbound/error response schemas), schemas passed to `zValidator(...)` or OpenAPI `request` blocks, and inline `.parse()`/`.safeParse()` calls in `route.ts` or `'use server'` files.",
    "Fixed-format string schemas (`z.uuid()`, `z.ulid()`, `z.email()`, `z.iso.*`, `z.enum(...)`, `z.literal(...)`), regex/piped/refined/transformed schemas, named schema references, test files, and generated files are excluded.",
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
