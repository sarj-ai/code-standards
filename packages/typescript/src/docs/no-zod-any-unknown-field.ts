/** @fileoverview no-zod-any-unknown-field — documentation and executable examples for `@sarj/no-zod-any-unknown-field`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_ZOD_ANY_UNKNOWN_FIELD_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Avoid `z.any()` and unrefined `z.unknown()` in Zod object fields.",
  rationale:
    "Declaring an object field as `z.any()` or unrefined `z.unknown()` punches a hole in the boundary contract, allowing arbitrary unvalidated payloads to pass into application logic.",
  remediation:
    "Model the field with a concrete Zod schema, a discriminated union, or `z.json()` for arbitrary JSON instead of `z.any()` or bare `z.unknown()`. Model recoverable fields with a concrete nullable schema and `.catch(null)` to keep malformed optional details from rejecting the rest of the object.",
  category: "correctness",
  limitations: [
    "Inspects direct property schemas inside Zod object factories and literal extension shapes, including `z.any()` in direct array, set, map, record and tuple element schemas.",
    "Allows `z.unknown()` in collection elements and open meta-schemas, and `z.unknown()` fields narrowed with `.transform(...)`, `.refine(...)`, `.superRefine(...)`, or `.pipe(...)`.",
    "Fields declared before a spread or a computed key that is not a local string constant are skipped because the later entry could replace them.",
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
      id: "zod-object-with-any-tuple-item",
      scenarioId: "tuple-item",
      title: "Object schema leaves a tuple item unvalidated with z.any()",
      outcome: "match",
      files: [
        {
          path: "src/webhook.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const Schema = z.object({ pair: z.tuple([z.string(), z.any()]) });\n",
        },
      ],
      focusPath: "src/webhook.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "zod-object-with-typed-tuple-item",
      scenarioId: "tuple-item",
      title: "Object schema declares concrete tuple items",
      outcome: "no-match",
      files: [
        {
          path: "src/webhook.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const Schema = z.object({ pair: z.tuple([z.string(), z.number()]) });\n",
        },
      ],
      focusPath: "src/webhook.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "zod-object-with-typed-field",
      title: "Object schema declares a concrete recoverable payload schema",
      outcome: "no-match",
      files: [
        {
          path: "src/webhook.ts",
          source:
            "import { z } from 'zod';\n" +
            "const PayloadSchema = z.strictObject({ status: z.enum(['ok', 'failed']) });\n" +
            "export const WebhookEventSchema = z.strictObject({ id: z.uuid(), payload: PayloadSchema.nullable().catch(null) });\n",
        },
      ],
      focusPath: "src/webhook.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
