/** @fileoverview prefer-zod-url-field — the documentation and executable examples of `@sarj/prefer-zod-url-field`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_ZOD_URL_FIELD_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Validate URL-named Zod fields with a URL or path schema.",
  rationale: "Validating URL syntax on a field can reject malformed addresses before they reach a client or a redirect.",
  remediation: "Choose the schema for the intended URL scheme, or reuse a named relative-path schema where the field carries paths.",
  category: "correctness",
  runtimeImports: ["zod"],
  limitations: [
    "Checks singular URL and URI names on direct fields of runtime-imported Zod object constructors.",
    "OAuth redirect fields, database connection URLs, named schemas, and string chains with an explicit format, regex or brand remain valid.",
    "Review accepted schemes and provider sentinels before changing validation.",
  ],
  examples: [
    { id: "prefer-zod-url-field-before", scenarioId: "prefer-zod-url-field-contract", title: "Implicit validation contract", outcome: "match", files: [{ path: "src/schema.ts", source: "import { z } from 'zod';\nconst WebhookSchema = z.object({ callbackUrl: z.string().min(1) });\n" }], focusPath: "src/schema.ts", expectedCount: 1, public: true },
    { id: "prefer-zod-url-field-after", scenarioId: "prefer-zod-url-field-contract", title: "Declared validation contract", outcome: "no-match", files: [{ path: "src/schema.ts", source: "import { z } from 'zod';\nconst WebhookSchema = z.object({ callbackUrl: z.httpUrl() });\n" }], focusPath: "src/schema.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
