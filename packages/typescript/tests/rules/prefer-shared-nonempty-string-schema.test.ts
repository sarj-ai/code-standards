// vitest: shared-module-graph
import rule from "../../src/rules/prefer-shared-nonempty-string-schema.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-shared-nonempty-string-schema", rule, {
  valid: [
    "import { z } from 'zod';\nconst NonEmptyStringSchema = z.string().min(1);\nconst MessageSchema = z.object({ phrase: NonEmptyStringSchema });\n",
    { name: "named schema definition", code: "import { z } from 'zod'; const RequiredTextSchema = z.string().nonempty();" },
    { name: "custom message and a domain format", code: "import { z } from 'zod'; const S = z.object({ label: z.string().min(1, 'Required'), itemId: z.string().min(1), callbackUrl: z.string().min(1), date: z.string().min(1).datetime() });" },
    { name: "different length and transform semantics", code: "import { z } from 'zod'; const S = z.object({ title: z.string().min(1).max(40), note: z.string().min(1).trim(), text: z.string().min(2) });" },
    { name: "not a Zod object field", code: "import { z } from 'zod'; const input = { label: z.string().min(1) };" },
  ],
  invalid: [
    { code: "import { z } from 'zod';\nconst MessageSchema = z.object({ phrase: z.string().min(1) });\n", errors: [{"messageId":"shared"}] },
    { name: "wrapped Zod 3 string", code: "import { z } from 'zod/v3'; const S = z.object({ label: z.string().min(1).nullable() });", errors: [{ messageId: "shared" }] },
    { name: "array element trim", code: "import { array, string } from 'zod/v4'; const S = array(string().trim().nonempty());", errors: [{ messageId: "shared" }] },
    { name: "chained array constructor", code: "import { z } from 'zod/v3'; const S = z.string().min(1).array();", errors: [{ messageId: "shared" }] },
    { name: "configured definitions", code: "import { z } from 'zod'; const S = z.object({ title: z.string().nonempty(), subject: z.string().trim().min(1) });", options: [{ schema: "RequiredTextSchema", trimmedSchema: "TrimmedTextSchema" }], errors: [{ messageId: "shared", data: { schema: "RequiredTextSchema" } }, { messageId: "shared", data: { schema: "TrimmedTextSchema" } }] },
    { name: "safeExtend and collection elements (set, record, partialRecord)", code: "import { z } from 'zod'; const Base = z.object({ id: z.uuid() }); const Ext = Base.safeExtend({ label: z.string().min(1) }); const Tags = z.set(z.string().trim().min(1)); const Labels = z.record(z.string(), z.string().min(1)); const Partial = z.partialRecord(z.enum(['a', 'b']), z.string().min(1));", errors: [{ messageId: "shared" }, { messageId: "shared" }, { messageId: "shared" }, { messageId: "shared" }] },
  ],
});
