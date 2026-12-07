/** @fileoverview prefer-shared-nonempty-string-schema — the documentation and executable examples of `@sarj/prefer-shared-nonempty-string-schema`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_SHARED_NONEMPTY_STRING_SCHEMA_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Reuse a shared schema for a stock non-empty string constraint.",
  rationale: "A shared schema gives fields that accept the same string domain consistent validation and error behavior.",
  remediation: "Declare or reuse the project's non-empty string schema and apply optionality and field metadata at its use. Use the separate trimmed schema only when whitespace is already stripped.",
  category: "maintainability",
  runtimeImports: ["zod"],
  limitations: [
    "Checks a direct Zod object field or array element with one stock minimum-one or nonempty check. A single trim before that check selects the trimmed schema.",
    "Preserves custom messages, identifier and URL fields, and chains with additional constraints or transformations.",
    "Options schema and trimmedSchema name project exports. The defaults are NonEmptyStringSchema and NonBlankStringSchema, respectively.",
  ],
  examples: [
    { id: "prefer-shared-nonempty-string-schema-before", scenarioId: "prefer-shared-nonempty-string-schema-contract", title: "Implicit validation contract", outcome: "match", files: [{ path: "src/schema.ts", source: "import { z } from 'zod';\nconst MessageSchema = z.object({ phrase: z.string().min(1) });\n" }], focusPath: "src/schema.ts", expectedCount: 1, public: true },
    { id: "prefer-shared-nonempty-string-schema-after", scenarioId: "prefer-shared-nonempty-string-schema-contract", title: "Declared validation contract", outcome: "no-match", files: [{ path: "src/schema.ts", source: "import { z } from 'zod';\nconst NonEmptyStringSchema = z.string().min(1);\nconst MessageSchema = z.object({ phrase: NonEmptyStringSchema });\n" }], focusPath: "src/schema.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
