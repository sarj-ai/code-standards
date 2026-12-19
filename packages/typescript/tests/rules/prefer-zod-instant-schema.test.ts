// vitest: shared-module-graph
import rule from "../../src/rules/prefer-zod-instant-schema.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-zod-instant-schema", rule, {
  valid: [
    "import { z } from 'zod';\nconst EventSchema = z.object({ createdAt: z.iso.datetime({ offset: true }), receivedTimestampMs: z.int() });\n",
    { name: "Zod 3 datetime and nullable dates", code: "import { z } from 'zod/v3'; const S = z.object({ createdAt: z.string().datetime(), archivedAt: z.date().nullable(), receivedAt: z.coerce.date() });" },
    { name: "Zod 4 named ISO namespace and epoch unit", code: "import { iso as ISO, int, strictObject } from 'zod/v4'; const S = strictObject({ received_at: ISO.datetime(), finishedAtMs: int() });" },
    { name: "explicit provider formats", code: "import { z } from 'zod'; const S = z.object({ providerTimestamp: z.string().regex(/^\\\\d+\\\\.\\\\d+$/u), archivedAt: ProviderInstantSchema, format: z.string() });" },
    { name: "non-Zod constructor", code: "import { z } from './our-schema.js'; const S = z.object({ createdAt: z.string() });" },
  ],
  invalid: [
    { code: "import { z } from 'zod';\nconst EventSchema = z.object({ createdAt: z.string(), receivedTimestamp: z.number() });\n", errors: [{"messageId":"stringInstant"},{"messageId":"numericInstant"}] },
    { name: "nullable strings", code: "import { z } from 'zod'; const S = z.looseObject({ archived_at: z.string().nullable() });", errors: [{ messageId: "stringInstant" }] },
    { name: "int constructor without a unit", code: "import { z } from 'zod/v4'; const S = z.object({ expiresAt: z.int().optional() });", errors: [{ messageId: "numericInstant" }] },
    { name: "extend and safeExtend instant fields with coerced string", code: "import { z } from 'zod/v4'; const Base = z.object({ id: z.uuid() }); const A = Base.extend({ createdAt: z.coerce.string(), startedAt: z.number() }); const B = Base.safeExtend({ updatedAt: z.string() });", errors: [{ messageId: "stringInstant" }, { messageId: "numericInstant" }, { messageId: "stringInstant" }] },
  ],
});
