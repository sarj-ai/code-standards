/** @fileoverview no-renamed-zod-brand — the documentation and executable examples of `@sarj/no-renamed-zod-brand`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_RENAMED_ZOD_BRAND_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Reuse an identifier's Zod brand instead of declaring a qualified copy of it.",
  rationale:
    "A brand such as `PanelTenantId` declared beside an existing `TenantId` gives one identifier two nominal types. Values of the two brands only meet through a fresh parse of a raw string, and the copy can validate less than the original.",
  remediation: "Import the existing `XSchema` for the identifier, or pipe a stricter local check into it (`z.string().min(1).pipe(XSchema)`), so the parsed value keeps the shared brand.",
  category: "correctness",
  limitations: [
    "Reports `.brand<\"QualifierX\">()` only when brand `X` ending in `Id`/`Ids` is declared in a non-test, non-generated file under the Oxlint working directory, and a same-line property, parameter or schema entry of this file named `x` (`tenantId` for `TenantId`) names the qualified brand, its schema or its binding.",
    "Qualified brands for a different entity (`EventHookId` beside `HookId`) are silent while no `hookId` field carries them. Brands that share only a role suffix (`PanelProviderId` and `WizardProviderId` with no `ProviderId` brand) are not compared.",
  ],
  examples: [
    { id: "shared-brand", title: "Import the identifier's brand", outcome: "no-match", files: [{ path: "src/ids.ts", source: "import { z } from 'zod';\nexport const TenantIdSchema = z.uuid().brand<'TenantId'>();\n" }, { path: "src/panel.ts", source: "import { z } from 'zod';\nimport { TenantIdSchema } from './ids';\nexport const PanelSchema = z.object({ tenantId: TenantIdSchema, label: z.string() });\n" }], focusPath: "src/panel.ts", expectedCount: 0, public: true },
    { id: "renamed-brand", title: "Do not rename the brand for one component", outcome: "match", files: [{ path: "src/ids.ts", source: "import { z } from 'zod';\nexport const TenantIdSchema = z.uuid().brand<'TenantId'>();\n" }, { path: "src/panel.ts", source: "import { z } from 'zod';\nconst PanelTenantIdSchema = z.string().brand<'PanelTenantId'>();\nexport const PanelSchema = z.object({ tenantId: PanelTenantIdSchema, label: z.string() });\n" }], focusPath: "src/panel.ts", expectedCount: 1, public: true },
  ],
} as const satisfies RuleDocumentation;
