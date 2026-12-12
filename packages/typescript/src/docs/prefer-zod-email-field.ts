/** @fileoverview prefer-zod-email-field — the documentation and executable examples of `@sarj/prefer-zod-email-field`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_ZOD_EMAIL_FIELD_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Validate email-named Zod fields with z.email() or a named email schema.",
  rationale:
    "Accepting an arbitrary `z.string()` for an email field lets malformed addresses cross the validation boundary and fail later during delivery, lookup, or identity matching.",
  remediation:
    "Use `z.email()` (or `.pipe(z.email())` / a shared `*EmailSchema`) on email address properties.",
  category: "correctness",
  runtimeImports: ["zod"],
  limitations: [
    "Checks direct properties ending in `email`, `Email`, or `_email` inside runtime-imported Zod object constructors.",
    "Non-address fields such as `emailBody`, `emailSubject`, `emailTemplate`, `emailDomain`, `emailHtml`, and `emailText`, as well as `z.email()`, Zod 3 `z.string().email()`, regex/piped/branded strings, named schemas, test files, and generated files are excluded.",
  ],
  examples: [
    {
      id: "prefer-zod-email-field-before",
      scenarioId: "prefer-zod-email-field-contract",
      title: "Unvalidated email field accepts arbitrary strings",
      outcome: "match",
      files: [
        {
          path: "src/schema.ts",
          source: "import { z } from 'zod';\nexport const InviteSchema = z.object({ email: z.string().min(1) });\n",
        },
      ],
      focusPath: "src/schema.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "prefer-zod-email-field-after",
      scenarioId: "prefer-zod-email-field-contract",
      title: "Email field validates address syntax at the boundary",
      outcome: "no-match",
      files: [
        {
          path: "src/schema.ts",
          source: "import { z } from 'zod';\nexport const InviteSchema = z.object({ email: z.email() });\n",
        },
      ],
      focusPath: "src/schema.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
