/** @fileoverview no-zod-any-unknown-field — documentation and executable examples for `@sarj/no-zod-any-unknown-field`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_ZOD_ANY_UNKNOWN_FIELD_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Avoid `z.any()` and unrefined `z.unknown()` fields inside `z.object()` and `z.strictObject()` schemas.",
  rationale:
    "Declaring an object field as `z.any()` or unrefined `z.unknown()` punches a hole in the boundary contract, allowing arbitrary unvalidated payloads to pass into application logic.",
  remediation:
    "Model the field with a concrete Zod schema, a discriminated union, or a bounded JSON-value schema instead of `z.any()` or bare `z.unknown()`.",
  category: "correctness",
  limitations: [
    "Inspects direct property schemas inside `z.object({...})` and `z.strictObject({...})` calls from an imported `zod` binding.",
    "Skips `z.looseObject(...)` and `.catchall(...)` open meta-schemas, `z.record(z.string(), z.unknown())` open JSON maps, and `z.unknown()` schemas narrowed with `.transform(...)`, `.refine(...)`, `.superRefine(...)`, or `.pipe(...)`.",
    "Test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "zod-object-with-unknown-field",
      title: "Object schema leaves a payload field unvalidated with z.unknown()",
      outcome: "match",
      files: [
        {
          path: "src/webhook.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const WebhookEventSchema = z.strictObject({ id: z.uuid(), payload: z.unknown() });\n",
        },
      ],
      focusPath: "src/webhook.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "zod-object-with-typed-field",
      title: "Object schema declares a concrete payload schema",
      outcome: "no-match",
      files: [
        {
          path: "src/webhook.ts",
          source:
            "import { z } from 'zod';\n" +
            "const PayloadSchema = z.strictObject({ status: z.enum(['ok', 'failed']) });\n" +
            "export const WebhookEventSchema = z.strictObject({ id: z.uuid(), payload: PayloadSchema });\n",
        },
      ],
      focusPath: "src/webhook.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
