// vitest: shared-module-graph
import { NO_SILENT_ZOD_RECOVERY_DOCUMENTATION as DOCS } from "../../src/docs/no-silent-zod-recovery.js";
import rule from "../../src/rules/no-silent-zod-recovery.js";
import { ruleTester } from "./_tester.js";

const [typedRows, droppedRows, emptiedList, configCatch] = DOCS.examples;

ruleTester().run("no-silent-zod-recovery", rule, {
  valid: [
    typedRows.files[0].source,
    { filename: "src/routes/list.tsx", code: "import { z } from 'zod'; export const Search = z.object({ page: z.number().catch(0) });" },
    { filename: "src/settings.ts", code: "import { z } from 'zod'; const Ssl = z.enum(['disable', 'require']).optional().catch((context) => { report(context.issues); return undefined; });" },
    "import { z } from 'zod'; const Rows = z.array(Row).transform((rows) => rows.flatMap((row) => (Row.safeParse(row).success ? [row] : [])));",
    "import { z } from 'zod'; const Rows = z.array(Row).transform((rows) => rows.filter((row) => Row.safeParse(row).success));",
    { filename: "src/settings.ts", code: "export const load = () => fetch(url).catch(() => null);" },
    { filename: "src/routes/list.tsx", code: "import { z } from 'zod'; export const Search = z.object({ tags: z.array(z.string()).catch([]) });" },
    "import { z } from 'zod'; const Rows = z.array(z.object({ id: z.string() })).catch((context) => { report(context.issues); return []; });",
    "import { z } from 'zod'; import { Row } from './row'; const Rows = z.array(Row).catch([]);",
    "import { z } from 'zod'; const Rows = z.array(z.object({ id: z.string() })).default([]);",
    "import { z } from 'zod'; const Rows = z.array(z.object({ id: z.string() }).keyof()).catch([]);",
    "import { z } from 'zod'; const { element } = z.object({ id: z.string() }); const Rows = z.array(element).catch([]);",
    "import { z } from 'zod'; const Row = z.object({ id: z.string() }); const loaded = load(Row).catch([]);",
    { filename: "src/batches.test.ts", code: droppedRows.files[0].source },
    "import { z } from 'zod'; const Rows = z.array(z.unknown()).transform((rows) => rows.flatMap((row) => { const p = Row.safeParse(row); if (p.success) return [p.data]; report('skipped invalid row', { issues: p.error.issues }); return []; }));",
    { filename: "src/client.ts", code: "import { z } from 'zod'; const ApiError = z.object({ error: z.string() }).catch({ error: '' }); export const read = (body) => ApiError.parse(body); export const url = process.env.API_URL;" },
    { filename: "src/worker.ts", code: "import { z } from 'zod'; const Reply = z.object({ text: z.string().catch('') }); const Env = z.object({ KEY: z.string() }); Env.parse(process.env); Reply.parse(body);" },
    { filename: "src/lib/settings.ts", code: "import { z } from 'zod'; const Saved = z.object({ theme: z.enum(['dark', 'light']).catch('light') }); export const load = () => Saved.parse(JSON.parse(readSaved()));" },
    { filename: "src/worker.ts", code: "import { z } from 'zod'; const Mode = z.object({ next: z.lazy(() => Mode).catch(null) }); export const home = process.env.HOME;" },
  ],
  invalid: [
    { code: droppedRows.files[0].source, errors: [{ messageId: "droppedRows" }] },
    { code: emptiedList.files[0].source, errors: [{ messageId: "droppedList" }] },
    {
      code: "import { z } from 'zod'; const Rows = z.array(z.looseObject({ id: z.string() })).nullish().catch(() => []);",
      errors: [{ messageId: "droppedList" }],
    },
    {
      filename: "src/settings.ts",
      code: "import { z } from 'zod'; const Row = z.strictObject({ id: z.string() }); const Rows = z.array(Row).catch([]);",
      errors: [{ messageId: "droppedList" }],
    },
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
    { filename: "src/worker.ts", code: "import { z } from 'zod'; const Mode = z.enum(['on', 'off']).catch('off'); const Env = z.object({ MODE: Mode }); export const env = Env.safeParse({ ...process.env });", errors: [{ messageId: "configCatch" }] },
    { filename: "src/worker.ts", code: "import { z } from 'zod'; export const mode = z.parse(z.enum(['on', 'off']).catch('off'), process.env.MODE);", errors: [{ messageId: "configCatch" }] },
    { filename: "src/read-backend-env.ts", code: "import { z } from 'zod'; export const Url = z.string().catch('');", errors: [{ messageId: "configCatch" }] },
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
