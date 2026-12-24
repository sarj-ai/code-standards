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
    { name: "standalone wrapper around ISO datetime or branded instant", code: "import { z } from 'zod/v4'; const S = z.object({ createdAt: z.optional(z.iso.datetime()), archivedAt: z.nullable(z.string()).brand<'IsoTimestamp'>() });" },
    {
      name: "the latest statically named field determines validation",
      code: "import { z } from 'zod'; const S = z.object({ createdAt: z.string(), ['created' + 'At']: z.iso.datetime() });",
    },
    {
      name: "unknown keys and spreads can override earlier fields",
      code: "import { z } from 'zod'; function schema(key: string) { return z.object({ createdAt: z.string(), [key]: z.iso.datetime() }); } const S = z.object({ expiresAt: z.number(), ...schema('expiresAt').shape });",
    },
    {
      name: "same-file schemas that declare an instant, a unit, a format, a type or a brand",
      code: "import { z } from 'zod'; const ProviderTimestampSchema = z.string(); const EpochSecondsSchema = z.number(); const Clock = z.iso.datetime(); const Typed: z.ZodType<Zoned> = z.string(); const Text = z.string(); const S = z.object({ sentAt: ProviderTimestampSchema, startAt: EpochSecondsSchema.optional(), endedAt: Clock.nullable(), createdAt: Typed, updatedAt: Text.brand<'Zoned'>(), closedAt: Text.regex(/^\\d+$/u) });",
    },
    {
      name: "a parameter or a later const is not the outer text schema",
      code: "import { z } from 'zod'; const Text = z.string(); function schema(Text: z.ZodType) { return z.object({ createdAt: Text }); } const S = z.object({ updatedAt: Later }); const Later = z.string();",
    },
  ],
  invalid: [
    { code: "import { z } from 'zod';\nconst EventSchema = z.object({ createdAt: z.string(), receivedTimestamp: z.number() });\n", errors: [{"messageId":"stringInstant"},{"messageId":"numericInstant"}] },
    { name: "nullable strings", code: "import { z } from 'zod'; const S = z.looseObject({ archived_at: z.string().nullable() });", errors: [{ messageId: "stringInstant" }] },
    { name: "int constructor without a unit", code: "import { z } from 'zod/v4'; const S = z.object({ expiresAt: z.int().optional() });", errors: [{ messageId: "numericInstant" }] },
    { name: "extend and safeExtend instant fields with coerced string", code: "import { z } from 'zod/v4'; const Base = z.object({ id: z.uuid() }); const A = Base.extend({ createdAt: z.coerce.string(), startedAt: z.number() }); const B = Base.safeExtend({ updatedAt: z.string() });", errors: [{ messageId: "stringInstant" }, { messageId: "numericInstant" }, { messageId: "stringInstant" }] },
    { name: "integer check without a unit", code: "import { z } from 'zod'; const S = z.object({ expiresAt: z.number().check(z.int()).positive() });", errors: [{ messageId: "numericInstant" }] },
    { name: "standalone wrapped string and numeric instants", code: "import { z } from 'zod/v4'; const S = z.object({ createdAt: z.optional(z.string()), expiresAt: z.nullish(z.int()) });", errors: [{ messageId: "stringInstant" }, { messageId: "numericInstant" }] },
    { name: "trimmed/bounded plain string and bigint/int64 instants", code: "import { z } from 'zod/v4'; const S = z.object({ createdAt: z.string().trim().min(1), expiresAt: z.int64(), receivedTimestamp: z.bigint() });", errors: [{ messageId: "stringInstant" }, { messageId: "numericInstant" }, { messageId: "numericInstant" }] },
    {
      name: "statically computed instant keys in object and extension shapes",
      code: "import { z } from 'zod'; const S = z.object({ ['createdAt']: z.string(), ['id']: z.uuid() }); const T = S.extend({ ['received' + 'Timestamp']: z.number() });",
      errors: [{ messageId: "stringInstant" }, { messageId: "numericInstant" }],
    },
    {
      name: "a static computed key cannot hide an unrelated instant field",
      code: "import { z } from 'zod'; const S = z.object({ expiresAt: z.string(), ['label']: z.string() });",
      errors: [{ messageId: "stringInstant" }],
    },
    {
      name: "an instant suffix can be split across string literals",
      code: "import { z } from 'zod'; const S = z.object({ ['createdA' + 't']: z.string() });",
      errors: [{ messageId: "stringInstant" }],
    },
    {
      name: "an instant suffix can contain an identifier escape",
      code: "import { z } from 'zod'; const S = z.object({ created\\u0041t: z.string() });",
      errors: [{ messageId: "stringInstant" }],
    },
    {
      name: "a same-file plain schema shared between fields",
      code: "import { z } from 'zod'; const optionalString = z.string().optional(); const LooseText = z.string().nullish().catch(null); const Count = z.int(); const S = z.object({ label: optionalString, createdAt: optionalString, updatedAt: z.optional(LooseText), startedAt: Count.nullable() });",
      errors: [{ messageId: "stringInstant" }, { messageId: "stringInstant" }, { messageId: "numericInstant" }],
    },
  ],
});
