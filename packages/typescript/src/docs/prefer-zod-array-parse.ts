/** @fileoverview prefer-zod-array-parse — the documentation and executable examples of `@sarj/prefer-zod-array-parse`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_ZOD_ARRAY_PARSE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Validate a homogeneous Zod batch with a collection schema.",
  rationale: "A collection schema makes the element contract and batch failure policy explicit. Mapping parse calls repeats that contract at each consumption site.",
  remediation: "Declare a module-level array schema with the same element schema and parse the collection once. Review indexed issue paths and behavior after the first failure.",
  category: "maintainability",
  autofix: "safe",
  runtimeImports: ["zod"],
  limitations: [
    "Checks an ordinary map call whose sole callback directly parses its sole parameter with an import-proven Zod constructor or stable local schema.",
    "Per-item safeParse, parse options, callbacks with extra work, imported schemas and tests are excluded.",
    "The code fix requires a first module initializer, only Zod imports, and a dense literal array of strings or booleans already accepted by a plain constructor. Other calls need a review of rejection order and issue paths.",
  ],
  examples: [
    { id: "prefer-zod-array-parse-before", scenarioId: "prefer-zod-array-parse-contract", title: "Implicit validation contract", outcome: "match", files: [{ path: "src/schema.ts", source: "import { z } from 'zod';\nconst ItemSchema = z.object({ name: z.string() });\nfunction load(rows: unknown[]) { return rows.map((row) => ItemSchema.parse(row)); }\n" }], focusPath: "src/schema.ts", expectedCount: 1, public: true },
    { id: "prefer-zod-array-parse-after", scenarioId: "prefer-zod-array-parse-contract", title: "Declared validation contract", outcome: "no-match", files: [{ path: "src/schema.ts", source: "import { z } from 'zod';\nconst ItemSchema = z.object({ name: z.string() });\nconst ItemsSchema = z.array(ItemSchema);\nfunction load(rows: unknown[]) { return ItemsSchema.parse(rows); }\n" }], focusPath: "src/schema.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
