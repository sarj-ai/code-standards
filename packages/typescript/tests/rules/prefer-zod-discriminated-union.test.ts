import rule from "../../src/rules/prefer-zod-discriminated-union.js";
import { ruleTester } from "./_tester.js";

const error = { messageId: "reuseTag" } as const;

ruleTester().run("prefer-zod-discriminated-union", rule, {
  valid: [
    "import { z } from 'zod'; z.union([z.object({ name: z.string() }), z.object({ id: z.number() })]);",
    "import { z } from 'zod'; z.union([z.object({ tag: z.literal(1).optional() }), z.object({ tag: z.literal(2) })]);",
    "import { z } from 'zod'; z.union([z.object({ tag: z.literal(1) }), z.object({ tag: z.literal(1) })]);",
    "import { z } from 'zod'; function f(z: Schema) { return z.union([z.object({ tag: z.literal(1) }), z.object({ tag: z.literal(2) })]); }",
  ],
  invalid: [
    { code: "import { z } from 'zod'; z.union([z.object({ tag: z.literal(1) }), z.object({ tag: z.literal(2) })]);", errors: [error] },
    { code: "import { z as schema } from 'zod/v4'; const First = schema.strictObject({ success: schema.literal(true) }); const Second = schema.object({ success: schema.literal(false) }); schema.union([First, Second]);", errors: [error] },
  ],
});
