// vitest: shared-module-graph
import { NO_SILENT_ZOD_RECOVERY_DOCUMENTATION as DOCS } from "../../src/docs/no-silent-zod-recovery.js";
import rule from "../../src/rules/no-silent-zod-recovery.js";
import { ruleTester } from "./_tester.js";

const [typedRows, droppedRows, configCatch] = DOCS.examples;

ruleTester().run("no-silent-zod-recovery", rule, {
  valid: [
    typedRows.files[0].source,
    { filename: "src/routes/list.tsx", code: "import { z } from 'zod'; export const Search = z.object({ page: z.number().catch(0) });" },
    { filename: "src/settings.ts", code: "import { z } from 'zod'; const Ssl = z.enum(['disable', 'require']).optional().catch((context) => { report(context.issues); return undefined; });" },
    "import { z } from 'zod'; const Rows = z.array(Row).transform((rows) => rows.flatMap((row) => (Row.safeParse(row).success ? [row] : [])));",
    "import { z } from 'zod'; const Rows = z.array(Row).transform((rows) => rows.filter((row) => Row.safeParse(row).success));",
    { filename: "src/settings.ts", code: "export const load = () => fetch(url).catch(() => null);" },
    { filename: "src/batches.test.ts", code: droppedRows.files[0].source },
  ],
  invalid: [
    { code: droppedRows.files[0].source, errors: [{ messageId: "droppedRows" }] },
    { filename: "src/settings.ts", code: configCatch.files[0].source, errors: [{ messageId: "configCatch" }] },
    {
      code: "import { z } from 'zod'; const Flags = z.array(z.unknown()).catch([]).transform((entries) => entries.flatMap((entry) => { const parsed = Flag.safeParse(entry); if (parsed.success) return [parsed.data]; return []; }));",
      errors: [{ messageId: "droppedRows" }],
    },
    { filename: "src/worker.ts", code: "import { z } from 'zod'; const Mode = z.enum(['on', 'off']).catch('off'); export const mode = Mode.parse(process.env.MODE);", errors: [{ messageId: "configCatch" }] },
    {
      code: "import { z } from 'zod'; const Rows = z.unknown().array().transform((rows) => rows.flatMap((row) => { const p = z.safeParse(Row, row); return !p.success ? [] : [p.data]; }));",
      errors: [{ messageId: "droppedRows" }],
    },
    {
      code: "import { z } from 'zod'; const Rows = z.array(z.any()).transform((rows) => rows.flatMap((row) => { const p = Row.safeParse(row); return p.success ? [p.data] : []; }));",
      errors: [{ messageId: "droppedRows" }],
    },
    {
      filename: "src/env.ts",
      code: "import { z } from 'zod'; export const Port = z.catch(z.int(), 8080);",
      errors: [{ messageId: "configCatch" }],
    },
    {
      code: "import { z } from 'zod'; const Rows = z.array(z.unknown()).transform((rows) => rows.filter((row) => Row.safeParse(row).success));",
      errors: [{ messageId: "droppedRows" }],
    },
    {
      code: "import { z } from 'zod'; const Rows = z.array(z.json()).transform((rows) => rows.flatMap((row) => { const p = z.safeParse(Row, row); return p.success ? [p.data] : []; }));",
      errors: [{ messageId: "droppedRows" }],
    },
  ],
});
