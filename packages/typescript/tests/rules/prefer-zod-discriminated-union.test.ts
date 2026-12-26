import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import rule from "../../src/rules/prefer-zod-discriminated-union.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "prefer-zod-discriminated-union-"));
writeFileSync(join(root, "values.ts"), "import { z } from 'zod';\nexport const FixedSchema = z.object({ source: z.literal('fixed') });\n");

const error = { messageId: "reuseTag" } as const;

ruleTester().run("prefer-zod-discriminated-union", rule, {
  valid: [
    "import { z } from 'zod'; z.union([z.object({ name: z.string() }), z.object({ id: z.number() })]);",
    "import { z } from 'zod'; z.union([z.object({ tag: z.literal(1).optional() }), z.object({ tag: z.literal(2) })]);",
    "import { z } from 'zod'; z.union([z.object({ tag: z.literal(1) }), z.object({ tag: z.literal(1) })]);",
    "import { z } from 'zod'; function f(z: Schema) { return z.union([z.object({ tag: z.literal(1) }), z.object({ tag: z.literal(2) })]); }",
    "import { z } from 'zod'; z.union([z.object({ language: z.enum(['en', 'ar']) }), z.object({ language: z.enum(['en', 'ar']) })]);",
    "import { z } from 'zod'; z.union([z.object({ tag: z.literal(1) }), makeSchema(2)]);",
  ],
  invalid: [
    {
      code: "import { z } from 'zod'; z.union([z.object({ tag: z.literal(1) }), z.object({ tag: z.literal(2) })]);",
      output: null,
      errors: [{ ...error, suggestions: [{ messageId: "reuseTag", output: 'import { z } from \'zod\'; z.discriminatedUnion("tag", [z.object({ tag: z.literal(1) }), z.object({ tag: z.literal(2) })]);' }] }],
    },
    {
      code: "import { z as schema } from 'zod/v4'; const First = schema.strictObject({ success: schema.literal(true) }); const Second = schema.object({ success: schema.literal(false) }); schema.union([First, Second]);",
      output: null,
      errors: [{ ...error, suggestions: [{ messageId: "reuseTag", output: 'import { z as schema } from \'zod/v4\'; const First = schema.strictObject({ success: schema.literal(true) }); const Second = schema.object({ success: schema.literal(false) }); schema.discriminatedUnion("success", [First, Second]);' }] }],
    },
    {
      filename: join(root, "union.ts"),
      code: "import { z } from 'zod'; import { FixedSchema } from './values.js'; z.union([FixedSchema, z.object({ source: z.literal('variable') })]);",
      output: null,
      errors: [{ ...error, suggestions: [{ messageId: "reuseTag", output: 'import { z } from \'zod\'; import { FixedSchema } from \'./values.js\'; z.discriminatedUnion("source", [FixedSchema, z.object({ source: z.literal(\'variable\') })]);' }] }],
    },
    {
      code: "import { z } from 'zod'; const Fixed = z.object({ source: z.literal('fixed') }).refine(Boolean); z.union([Fixed.transform((value) => value), z.object({ source: z.enum(['global', 'scenario']) })]);",
      output: null,
      errors: [{ ...error, suggestions: [{ messageId: "reuseTag", output: 'import { z } from \'zod\'; const Fixed = z.object({ source: z.literal(\'fixed\') }).refine(Boolean); z.discriminatedUnion("source", [Fixed.transform((value) => value), z.object({ source: z.enum([\'global\', \'scenario\']) })]);' }] }],
    },
    {
      code: "import { z } from 'zod'; z.union([z.object({ kind: z.literal('a'), version: z.literal(1) }), z.object({ kind: z.literal('b'), version: z.literal(2) })]);",
      output: null,
      errors: [{ ...error, suggestions: [] }],
    },
    {
      code: "import { z } from 'zod'; const U: z.ZodUnion<readonly [z.ZodType, z.ZodType]> = z.union([z.object({ kind: z.literal('a') }), z.object({ kind: z.literal('b') })]);",
      output: null,
      errors: [{ ...error, suggestions: [] }],
    },
    {
      code: "import { z } from 'zod'; const Base = z.strictObject({ id: z.uuid() }); const A = Base.extend({ kind: z.literal('a').describe('A') }).readonly(); const B = Base.safeExtend({ kind: z.literal('b') }).readonly(); z.union([A, B]);",
      output: null,
      errors: [{ ...error, suggestions: [{ messageId: "reuseTag", output: 'import { z } from \'zod\'; const Base = z.strictObject({ id: z.uuid() }); const A = Base.extend({ kind: z.literal(\'a\').describe(\'A\') }).readonly(); const B = Base.safeExtend({ kind: z.literal(\'b\') }).readonly(); z.discriminatedUnion("kind", [A, B]);' }] }],
    },
    {
      code: "import { literal, object, strictObject, union } from 'zod/v4'; const A = strictObject({ kind: literal('a') }).loose(); const B = object({ kind: literal('b') }); union([A, B]);",
      output: null,
      errors: [{ ...error, suggestions: [] }],
    },
  ],
});
