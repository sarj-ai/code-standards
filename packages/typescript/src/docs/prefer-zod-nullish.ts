/** @fileoverview prefer-zod-nullish — examples of the Zod nullish shorthand. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_ZOD_NULLISH_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use `.nullish()` for a Zod schema that accepts both null and undefined.",
  rationale: "A reader scanning a list of fields has to check two calls to see which values may be absent. Zod's `.nullish()` creates the same optional wrapper around the same nullable schema.",
  remediation: "Replace `.nullable().optional()` with `.nullish()`. Keep the reverse order when the outer wrapper must be nullable.",
  category: "maintainability",
  autofix: "safe",
  runtimeImports: ["zod"],
  limitations: [
    "Checks direct factory calls imported from `zod` or `zod/v4`. Named schemas, intervening methods, generated files and comments between the calls are skipped.",
    "The fix assumes the standard Zod methods. It leaves `.optional().nullable()` alone because that changes which schema `.unwrap()` returns.",
  ],
  examples: [
    { id: "nullable-optional", scenarioId: "patch", title: "Two calls allow an omitted or null label", outcome: "match", files: [{ path: "src/schema.ts", source: "import { z } from 'zod';\nconst PatchSchema = z.object({ label: z.string().nullable().optional() });\n" }], focusPath: "src/schema.ts", expectedCount: 1, public: true },
    { id: "nullish", scenarioId: "patch", title: "One call allows an omitted or null label", outcome: "no-match", files: [{ path: "src/schema.ts", source: "import { z } from 'zod';\nconst PatchSchema = z.object({ label: z.string().nullish() });\n" }], focusPath: "src/schema.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
