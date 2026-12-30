/** @fileoverview prefer-zod-email-field — the documentation and executable examples of `@sarj/prefer-zod-email-field`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_ZOD_EMAIL_FIELD_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Validate email-named Zod fields with z.email() or a named email schema.",
  rationale:
    "Accepting an arbitrary `z.string()` for an email field lets malformed addresses cross the validation boundary and fail later during delivery, lookup, or identity matching.",
  remediation:
    "Use `z.email()` (or `.pipe(z.email())` / a shared `*EmailSchema`) on email address properties, and `z.array(z.email())` on email address lists.",
  category: "correctness",
  runtimeImports: ["zod"],
  limitations: [
    "Checks direct properties of runtime-imported Zod `object`/`strictObject`/`looseObject` shapes and `.extend()`/`.safeExtend()` object literals, including Zod Mini's `z.extend(Base, {...})`, whose name ends in `email`, `Email`, `_email`, or a separated `EMAIL` token, optionally followed by `Address`/`_address`/`_ADDRESS`.",
    "Plural email names (`emails`, `*Emails`, `*_emails`, `*_EMAILS`, `*EmailAddresses`) are checked only when declared as `z.array(z.string())` or `z.string().array()`; a plural plain string such as a delimited environment value is not reported.",
    "Names that do not end in an email token (for example `emailBody`, `emailSubject`, `emailTemplate`, `emailDomain`, `VOICEMAIL`), `z.email()`, Zod 3 `z.string().email()`, regex/refined/piped/transformed/branded strings, `.check()` or `.with()` calls with anything but length, trim, case or normalize checks, named schemas, test files, and generated files are not reported.",
    "Provider-mirrored values whose producer accepts non-address text (for example Git commit author emails) cannot be distinguished by name; parse them with a named schema that documents the provider format, or suppress the diagnostic with a reason.",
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
