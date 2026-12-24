/** @fileoverview prefer-zod-instant-schema — the documentation and executable examples of `@sarj/prefer-zod-instant-schema`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_ZOD_INSTANT_SCHEMA_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Declare a datetime format or explicit time unit on Zod instant fields.",
  rationale: "A field that accepts any text can carry malformed timestamps. A numeric instant with no stated unit is easy to misinterpret when it moves between systems.",
  remediation: "Validate the serialized datetime with an ISO or named instant schema. Keep numeric wire values with an explicit time unit or use a named schema for their epoch or relative offset.",
  category: "correctness",
  runtimeImports: ["zod"],
  limitations: [
    "Checks direct object fields whose resolved names have an instant suffix, including statically known computed keys and escaped characters. A spread or unresolved key can override earlier fields, which are skipped.",
    "Reads a field through one same-file `const` schema without a type annotation. A schema whose name mentions an instant, a date or a time unit counts as a named instant schema, and an imported schema is not read.",
    "Date constructors, ISO formats, custom formats and numeric field names with units are outside the check.",
    "Changing a format or time representation requires reviewing the wire contract, including alternatives such as RFC 2822 and decimal provider timestamps.",
  ],
  examples: [
    { id: "prefer-zod-instant-schema-before", scenarioId: "prefer-zod-instant-schema-contract", title: "Implicit validation contract", outcome: "match", files: [{ path: "src/schema.ts", source: "import { z } from 'zod';\nconst EventSchema = z.object({ createdAt: z.string(), receivedTimestamp: z.number() });\n" }], focusPath: "src/schema.ts", expectedCount: 2, public: true },
    { id: "prefer-zod-instant-schema-after", scenarioId: "prefer-zod-instant-schema-contract", title: "Declared validation contract", outcome: "no-match", files: [{ path: "src/schema.ts", source: "import { z } from 'zod';\nconst EventSchema = z.object({ createdAt: z.iso.datetime({ offset: true }), receivedTimestampMs: z.int() });\n" }], focusPath: "src/schema.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
