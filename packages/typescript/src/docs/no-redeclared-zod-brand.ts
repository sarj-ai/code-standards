/** @fileoverview no-redeclared-zod-brand — the documentation and executable examples of `@sarj/no-redeclared-zod-brand`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_REDECLARED_ZOD_BRAND_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Declare each Zod brand name once, so every value of the brand passed the same schema.",
  rationale: "Zod brands compare by name, so a second `.brand<\"OrganizationId\">()` over a weaker schema mints values that every consumer of the stricter declaration accepts.",
  remediation: "Export one `XSchema = base.brand<\"X\">()` from an ids module and import it wherever the brand is needed.",
  category: "correctness",
  limitations: [
    "Indexes `.brand<\"Name\">()` calls in non-test, non-generated TypeScript files under the Oxlint working directory and compares the whitespace-free text of each receiver; identical copies, same-file redeclarations and `Imported.brand<\"X\">()` over an exported schema that already carries brand X are not reported; other equivalent schemas written differently are.",
    "Effect `Schema.brand(...)` and brands declared through computed names are not inspected; the index is built once per process.",
  ],
  examples: [
    { id: "shared-brand", title: "Import the one brand declaration", outcome: "no-match", files: [{ path: "src/actions.ts", source: "import { z } from 'zod';\nimport { OrganizationIdSchema } from './ids';\nexport const InputSchema = z.object({ organizationId: OrganizationIdSchema });\n" }, { path: "src/ids.ts", source: "import { z } from 'zod';\nexport const OrganizationIdSchema = z.uuid().brand<'OrganizationId'>();\n" }], focusPath: "src/actions.ts", expectedCount: 0, public: true },
    { id: "redeclared-brand", title: "Do not declare the brand again over another schema", outcome: "match", files: [{ path: "src/actions.ts", source: "import { z } from 'zod';\nexport const InputSchema = z.object({ organizationId: z.string().min(1).brand<'OrganizationId'>() });\n" }, { path: "src/ids.ts", source: "import { z } from 'zod';\nexport const OrganizationIdSchema = z.uuid().brand<'OrganizationId'>();\n" }], focusPath: "src/actions.ts", expectedCount: 1, public: true },
  ],
} as const satisfies RuleDocumentation;
