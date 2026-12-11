// vitest: shared-module-graph
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import rule from "../../src/rules/no-redeclared-zod-brand.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "no-redeclared-zod-brand-"));
mkdirSync(join(root, "src"));
writeFileSync(join(root, "src/ids.ts"), "import { z } from 'zod';\nexport const OrganizationIdSchema = z.uuid().brand<'OrganizationId'>();\nexport const RunIdSchema = z.string().regex(/^run-[0-9a-f]{24}$/u).brand<'RunId'>();\n");
writeFileSync(join(root, "src/schemas.ts"), "import { z } from 'zod';\nconst ClientIdSchema = z.string().regex(/^[a-z]+$/u).brand<'ClientId'>();\nexport { ClientIdSchema as ZClientId };\n");
writeFileSync(join(root, "src/copy.ts"), "import { z } from 'zod';\nconst ItemIdSchema = z.uuid().brand<'ItemId'>();\n");
const at = (path: string): string => join(root, path);

ruleTester({ cwd: root }).run("no-redeclared-zod-brand", rule, {
  valid: [
    { filename: at("src/ids.ts"), code: "import { z } from 'zod';\nexport const OrganizationIdSchema = z.uuid().brand<'OrganizationId'>();\n" },
    { filename: at("src/actions.ts"), code: "import { z } from 'zod';\nimport { OrganizationIdSchema } from './ids';\nconst Input = z.object({ organizationId: OrganizationIdSchema });\n" },
    { filename: at("src/other.ts"), code: "import { z } from 'zod';\nconst Input = z.object({ organizationId: z.uuid().brand<'OrganizationId'>() });\n" },
    { filename: at("src/ids-reexport.ts"), code: "import { ZClientId } from './schemas';\nexport const ClientIdSchema = ZClientId.brand<'ClientId'>();\n" },
    { filename: at("src/item.ts"), code: "import { z } from 'zod';\nconst ItemIdSchema = z.uuid().brand<'ItemId'>();\n" },
    { filename: at("src/actions.test.ts"), code: "import { z } from 'zod';\nconst Id = z.string().brand<'OrganizationId'>();\n" },
  ],
  invalid: [
    { filename: at("src/actions.ts"), code: "import { z } from 'zod';\nconst Input = z.object({ organizationId: z.string().min(1).brand<'OrganizationId'>() });\n", errors: [{ messageId: "redeclaredBrand" }] },
    { filename: at("src/rows.ts"), code: "import { z } from 'zod';\nexport const RunIdSchema = z\n  .string()\n  .brand<'RunId'>();\n", errors: [{ messageId: "redeclaredBrand" }] },
  ],
});
