// vitest: shared-module-graph
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import rule from "../../src/rules/no-renamed-zod-brand.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "no-renamed-zod-brand-"));
mkdirSync(join(root, "src"));
writeFileSync(
  join(root, "src/ids.ts"),
  "import { z } from 'zod';\nexport const TenantIdSchema = z.uuid().brand<'TenantId'>();\nexport const LineIdSchema = z.string().brand<'LineId'>();\nexport const HookIdSchema = z.string().brand<'HookId'>();\nexport const TrunkIdSchema = z.string().brand<'TrunkId'>();\n",
);
writeFileSync(join(root, "src/ids.test.ts"), "import { z } from 'zod';\nexport const SeatIdSchema = z.string().brand<'SeatId'>();\n");
const at = (path: string): string => join(root, path);
const error = { messageId: "renamedBrand" } as const;

ruleTester({ cwd: root }).run("no-renamed-zod-brand", rule, {
  valid: [
    { filename: at("src/panel.ts"), code: "import { z } from 'zod';\nimport { TenantIdSchema } from './ids';\nexport const PanelSchema = z.object({ tenantId: TenantIdSchema });\n" },
    { filename: at("src/panel.ts"), code: "import { z } from 'zod';\nimport { TenantIdSchema } from './ids';\nexport const PanelSchema = z.object({ tenantId: z.string().min(1).pipe(TenantIdSchema) });\n" },
    { filename: at("src/hooks.ts"), code: "import { z } from 'zod';\nconst EventHookIdSchema = z.uuid().brand<'EventHookId'>();\nexport const EventHookSchema = z.object({ id: EventHookIdSchema });\nexport const PickSchema = z.object({ hookConfigId: EventHookIdSchema });\n" },
    { filename: at("src/hooks.ts"), code: "import { z } from 'zod';\nconst HookCreatorIdSchema = z.string().brand<'HookCreatorId'>();\nexport const HookSchema = z.object({ creatorId: HookCreatorIdSchema });\n" },
    { filename: at("src/trunks.ts"), code: "import { z } from 'zod';\nconst InboundTrunkIdSchema = z.string().brand<'InboundTrunkId'>();\nexport const TrunksSchema = z.object({ inboundTrunkId: InboundTrunkIdSchema, trunkId: z.string() });\n" },
    { filename: at("src/routing.ts"), code: "import { z } from 'zod';\nconst RoutingLineIdSchema = z.string().brand<'RoutingLineId'>();\nexport const RouteSchema = z.object({ connectionId: RoutingLineIdSchema });\n" },
    { filename: at("src/seats.ts"), code: "import { z } from 'zod';\nconst PanelSeatIdSchema = z.string().brand<'PanelSeatId'>();\nexport const SeatSchema = z.object({ seatId: PanelSeatIdSchema });\n" },
    { filename: at("src/panel.test.ts"), code: "import { z } from 'zod';\nconst PanelTenantIdSchema = z.string().brand<'PanelTenantId'>();\nexport const PanelSchema = z.object({ tenantId: PanelTenantIdSchema });\n" },
  ],
  invalid: [
    {
      filename: at("src/panel.tsx"),
      code: "import { z } from 'zod';\nexport const PanelTenantIdSchema = z\n  .string()\n  .brand<'PanelTenantId'>();\nexport interface PanelProps {\n  tenantId: z.infer<typeof PanelTenantIdSchema> | undefined;\n}\n",
      errors: [error],
    },
    {
      filename: at("src/wizard.ts"),
      code: "import { z } from 'zod';\nconst WizardTenantIdSchema = z.string().min(1, 'Tenant is required').brand<'WizardTenantId'>();\nexport const WizardSchema = z.object({ tenantId: WizardTenantIdSchema, label: z.string() });\n",
      errors: [error],
    },
    {
      filename: at("src/dialog.tsx"),
      code: "import { z } from 'zod';\nexport const DialogLineIdSchema = z.string().min(1).brand<'DialogLineId'>();\nexport type DialogLineId = z.infer<typeof DialogLineIdSchema>;\ninterface DialogProps {\n  lineId: DialogLineId;\n}\nexport function open(props: DialogProps): DialogProps { return props; }\n",
      errors: [error],
    },
    {
      filename: at("src/hooks.ts"),
      code: "import { z } from 'zod';\nexport const HookSchema = z.object({ tenantId: z.string().brand<'HookTenantId'>().nullable() });\n",
      errors: [error],
    },
  ],
});
