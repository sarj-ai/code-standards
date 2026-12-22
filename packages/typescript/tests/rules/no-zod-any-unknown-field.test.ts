import rule from "../../src/rules/no-zod-any-unknown-field.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-zod-any-unknown-field", rule, {
  valid: [
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod";
        import { KEY } from "./keys";
        const PAYLOAD = "payload";
        export const ReplacedSchema = z.object({ payload: z.unknown(), [PAYLOAD]: z.json() });
        export const OpaqueSchema = z.object({ payload: z.unknown(), [KEY]: z.string() });
      `,
    },
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod";
        const DetailSchema = z.object({ id: z.uuid() });
        export const ErrorSchema = z.object({
          code: z.string(),
          detail: DetailSchema.nullable().catch(null),
          entry: z.tuple([z.string(), z.number()]).rest(z.boolean()),
          replacedRest: z.tuple([z.string()], z.any()).rest(z.number()),
          chainedRest: z.tuple([z.string()]).rest(z.any()).rest(z.number()),
          unknownItems: z.tuple([z.unknown()]).rest(z.unknown()),
        });
      `,
    },
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod";
        export const EventSchema = z.strictObject({
          id: z.uuid(),
          metadata: z.record(z.string(), z.unknown()),
          parsed: z.unknown().transform((v) => String(v)),
          wrappedParsed: z.optional(z.unknown()).transform((v) => String(v)),
        });
      `,
    },
    {
      filename: "src/meta.ts",
      code: `
        import { z } from "zod";
        export const OpenApiMediaSchema = z.looseObject({ schema: z.unknown().optional() });
        export const JsonMetaSchema = z.object({ const: z.unknown().optional() }).catchall(z.unknown());
      `,
    },
    {
      filename: "src/webhook.test.ts",
      code: `
        import { z } from "zod";
        export const EventSchema = z.object({ payload: z.any() });
      `,
    },
  ],
  invalid: [
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod";
        const METADATA = "llm_metadata";
        export const ItemSchema = z.object({ action: z.unknown(), [METADATA]: z.string() });
        export const KeyedSchema = z.object({ [METADATA]: z.any(), ["raw"]: z.unknown() });
      `,
      errors: [
        { messageId: "noZodUnknownField", data: { field: "action" } },
        { messageId: "noZodAnyField", data: { field: "llm_metadata" } },
        { messageId: "noZodUnknownField", data: { field: "raw" } },
      ],
    },
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod";
        export const TupleSchema = z.object({
          entry: z.tuple([z.string(), z.optional(z.any())]),
          more: z.tuple([z.string()], z.any()),
          rest: z.tuple([z.string()]).rest(z.any()),
          replacedRest: z.tuple([z.string()]).rest(z.number()).rest(z.any()),
        });
      `,
      errors: [{ messageId: "noZodAnyField" }, { messageId: "noZodAnyField" }, { messageId: "noZodAnyField" }, { messageId: "noZodAnyField" }],
    },
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod";
        export const EventSchema = z.object({ id: z.uuid(), payload: z.any() });
      `,
      errors: [{ messageId: "noZodAnyField" }],
    },
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod";
        export const EventSchema = z.strictObject({ id: z.uuid(), payload: z.unknown().optional() });
      `,
      errors: [{ messageId: "noZodUnknownField" }],
    },
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod";
        export const EventSchema = z.object({ items: z.array(z.any()) });
      `,
      errors: [{ messageId: "noZodAnyField" }],
    },
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod";
        export const EventSchema = z.object({ bag: z.record(z.string(), z.any()) });
      `,
      errors: [{ messageId: "noZodAnyField" }],
    },
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod";
        export const LooseEventSchema = z.looseObject({ payload: z.any() });
      `,
      errors: [{ messageId: "noZodAnyField" }],
    },
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod";
        export const CollectionEventSchema = z.object({
          tags: z.set(z.any()),
          entries: z.map(z.string(), z.any()),
          extras: z.partialRecord(z.enum(["a", "b"]), z.any()),
        });
      `,
      errors: [{ messageId: "noZodAnyField" }, { messageId: "noZodAnyField" }, { messageId: "noZodAnyField" }],
    },
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod";
        const Base = z.strictObject({ id: z.uuid() });
        export const ExtendedEventSchema = Base.extend({ payload: z.any() });
        export const SafeExtendedEventSchema = Base.safeExtend({ meta: z.unknown().optional() });
      `,
      errors: [{ messageId: "noZodAnyField" }, { messageId: "noZodUnknownField" }],
    },
    {
      filename: "src/webhook.ts",
      code: `
        import { z } from "zod/v4";
        export const WrappedEventSchema = z.strictObject({
          payload: z.optional(z.any()),
          meta: z.nullish(z.unknown()),
          items: z.optional(z.array(z.nullable(z.any()))),
          frozen: z.readonly(z.unknown()),
          required: z.nonoptional(z.any()),
          extras: z.looseRecord(z.string(), z.any()),
        });
      `,
      errors: [
        { messageId: "noZodAnyField" },
        { messageId: "noZodUnknownField" },
        { messageId: "noZodAnyField" },
        { messageId: "noZodUnknownField" },
        { messageId: "noZodAnyField" },
        { messageId: "noZodAnyField" },
      ],
    },
  ],
});
