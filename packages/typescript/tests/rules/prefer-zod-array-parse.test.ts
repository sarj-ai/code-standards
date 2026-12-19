// vitest: shared-module-graph
import rule from "../../src/rules/prefer-zod-array-parse.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-zod-array-parse", rule, {
  valid: [
    "import { z } from 'zod';\nconst ItemSchema = z.object({ name: z.string() });\nconst ItemsSchema = z.array(ItemSchema);\nfunction load(rows: unknown[]) { return ItemsSchema.parse(rows); }\n",
    { name: "per-item result policy", code: "import { z } from 'zod'; const S = z.string(); rows.map(row => S.safeParse(row));" },
    { name: "unrelated parser", code: "import { z } from 'zod'; rows.map(row => JSON.parse(row)); rows.map(row => OtherSchema.parse(row));" },
    { name: "custom batch callback", code: "import { z } from 'zod'; const S = z.string(); rows.map(row => { log(row); return S.parse(row); });" },
    { name: "named callback options", code: "import { z } from 'zod'; const S = z.string(); rows.map(row => S.parse(row, options));" },
  ],
  invalid: [
    { code: "import { z } from 'zod';\nconst ItemSchema = z.object({ name: z.string() });\nfunction load(rows: unknown[]) { return rows.map((row) => ItemSchema.parse(row)); }\n", errors: [{"messageId":"batchParse"}] },
    { name: "unchanged dense array fix", code: "import { z } from 'zod'; const values = ['a', 'b'].map(value => z.string().parse(value));", errors: [{ messageId: "batchParse" }], output: "import { z } from 'zod'; const values = z.array(z.string()).parse(['a', 'b']);" },
    { name: "sparse array has no fix", code: "import { z } from 'zod'; const values = ['a', , 'b'].map(value => z.string().parse(value));", errors: [{ messageId: "batchParse" }], output: null },
    { name: "failed parse has no fix", code: "import { z } from 'zod'; const values = [42].map(value => z.string().parse(value));", errors: [{ messageId: "batchParse" }], output: null },
    { name: "preceding code can change the factory", code: "import { z } from 'zod'; z.array = customFactory; const values = ['a'].map(value => z.string().parse(value));", errors: [{ messageId: "batchParse" }], output: null },
    { name: "other imports can affect array behavior", code: "import './array-runtime.js'; import { z } from 'zod'; const values = ['a'].map(value => z.string().parse(value));", errors: [{ messageId: "batchParse" }], output: null },
    { name: "Zod 4 standalone parse", code: "import { parse, string } from 'zod/v4'; const S = string(); const values = rows.map(value => parse(S, value));", errors: [{ messageId: "batchParse" }] },
    { name: "Array.from with Zod parse mapper", code: "import { z } from 'zod'; const ItemSchema = z.object({ name: z.string() }); export const load = (rows: Iterable<unknown>) => Array.from(rows, (row) => ItemSchema.parse(row));", errors: [{ messageId: "batchParse" }] },
  ],
});
