/** @fileoverview no-silent-zod-recovery — the documentation and executable examples of `@sarj/no-silent-zod-recovery`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SILENT_ZOD_RECOVERY_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Do not recover from a Zod parse failure with a value that is also legal data.",
  rationale: "A list schema that drops rows failing `safeParse` hides records the producer sent, `.catch([])` on a list of objects discards every row when one is invalid, and `.catch(value)` on a configuration key turns a typo into the fallback, so drift is indistinguishable from real data.",
  remediation: "Log the id and issues of each dropped row, or parse with `z.array(RowSchema)` if one bad row should fail the whole list. Let configuration parsing fail on an invalid value once the deployed values are known to be valid.",
  category: "correctness",
  limitations: [
    "Reports a `flatMap` whose callback `safeParse`s its row and returns `[]`, only inside the `.transform(...)` of a Zod chain that contains `z.array(z.unknown())`. A callback that reads the parse `error` is not reported.",
    "Reports `.catch([])` and `.catch(() => [])` on `z.array(...)` only when the row schema is a Zod object, written inline or as an earlier `const` in the same file. An object list read from a URL or browser storage is also reported; log the issues in a callback before falling back there.",
    "Reports other `.catch(value)` with a non-function argument on a Zod chain only in modules named `env` or `config`, or when the schema parses `process.env` in the same file; callbacks that can log the issues are not reported.",
  ],
  examples: [
    { id: "typed-rows", title: "Parse each row with its schema", outcome: "no-match", files: [{ path: "src/batches.ts", source: "import { z } from 'zod';\nconst BatchSchema = z.object({ id: z.string() });\nexport const ListBatchesSchema = z.object({ batches: z.array(BatchSchema), cursor: z.string().nullable() });\n" }], focusPath: "src/batches.ts", expectedCount: 0, public: true },
    { id: "dropped-rows", title: "Do not drop rows that fail to parse", outcome: "match", files: [{ path: "src/batches.ts", source: "import { z } from 'zod';\nconst BatchSchema = z.object({ id: z.string() });\nexport const ListBatchesSchema = z.object({ batches: z.array(z.unknown()) }).transform(({ batches }) => ({\n  batches: batches.flatMap((row) => {\n    const parsed = BatchSchema.safeParse(row);\n    return parsed.success ? [parsed.data] : [];\n  }),\n}));\n" }], focusPath: "src/batches.ts", expectedCount: 1, public: true },
    { id: "emptied-list", title: "Do not empty the list when one row is invalid", outcome: "match", files: [{ path: "src/insights.ts", source: "import { z } from 'zod';\nconst InsightSchema = z.object({ id: z.string(), title: z.string() });\nexport const CallSchema = z.object({ insights: z.array(InsightSchema).catch([]).default([]) });\n" }], focusPath: "src/insights.ts", expectedCount: 1, public: false },
    { id: "config-catch", title: "Do not catch an invalid setting", outcome: "match", files: [{ path: "src/settings.ts", source: "import { z } from 'zod';\nconst DatabaseSslSchema = z.enum(['disable', 'require']).optional().catch(undefined);\nexport const settings = z.object({ DATABASE_SSL: DatabaseSslSchema }).parse({ ...process.env });\n" }], focusPath: "src/settings.ts", expectedCount: 1, public: false },
  ],
} as const satisfies RuleDocumentation;
