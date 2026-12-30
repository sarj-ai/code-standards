import { expect, expectTypeOf, it } from "vitest";
import { z } from "zod";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-zod-nullish.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const error = { messageId: "preferZodNullish" };
const schema = "import { z } from 'zod'; const LabelSchema = z.string().nullable().optional();";

ruleTester().run("prefer-zod-nullish", rule, {
  valid: [
    { name: "already nullish", code: "import { z } from 'zod'; z.string().nullish();" },
    { name: "outer nullable", code: "import { z } from 'zod'; z.string().optional().nullable();" },
    { name: "intervening method", code: "import { z } from 'zod'; z.string().nullable().describe('label').optional();" },
    { name: "method before wrappers", code: "import { z } from 'zod'; z.string().trim().nullable().optional();" },
    { name: "opaque receiver", code: "import { z } from 'zod'; const Base = z.string(); Base.nullable().optional();" },
    { name: "shadowed name", code: "import { z } from 'zod'; function build(z) { return z.string().nullable().optional(); }" },
    { name: "foreign factory", code: "import { z } from 'other'; z.string().nullable().optional();" },
    { name: "type import", code: "import type { z } from 'zod'; z.string().nullable().optional();" },
    { name: "other Zod entry", code: "import { z } from 'zod/v3'; z.string().nullable().optional();" },
    { name: "mini", code: "import { z } from 'zod/mini'; z.string().nullable().optional();" },
    { name: "parsed value", code: "import { z } from 'zod'; z.any().parse(input).nullable().optional();" },
    { name: "comment in edit", code: "import { z } from 'zod'; z.number().nullable() /* absent */ .optional();" },
    { name: "grouped inner call", code: "import { z } from 'zod'; (z.string().nullable()).optional();" },
    { name: "optional chain", code: "import { z } from 'zod'; z.string()?.nullable().optional();" },
    { name: "wrapper arguments", code: "import { z } from 'zod'; z.string().nullable(options).optional();" },
    { name: "generated header", code: `// @generated\n${schema}` },
    { name: "generated path", filename: "src/schema.gen.ts", code: schema },
  ],
  invalid: [
    {
      name: "direct schema",
      code: schema,
      output: "import { z } from 'zod'; const LabelSchema = z.string().nullish();",
      errors: [error],
    },
    {
      name: "two fields and a following default",
      code: "import * as s from 'zod/v4'; s.object({ enabled: s.boolean().nullable().optional().default(null), count: s.number().nullable().optional() });",
      output: "import * as s from 'zod/v4'; s.object({ enabled: s.boolean().nullish().default(null), count: s.number().nullish() });",
      errors: [error, error],
    },
    {
      name: "renamed import with comment in the factory and multiline wrappers",
      code: "import { string as text } from 'zod'; text(/* عربي */)\n  .nullable()\n  .optional();",
      output: "import { string as text } from 'zod'; text(/* عربي */).nullish();",
      errors: [error],
    },
    {
      name: "preserves datetime options",
      code: "import { z as schema } from 'zod'; schema.iso.datetime({ offset: true }).nullable().optional();",
      output: "import { z as schema } from 'zod'; schema.iso.datetime({ offset: true }).nullish();",
      errors: [error],
    },
  ],
});

const LabelSchema = z.string();
const ExplicitSchema = LabelSchema.nullable().optional();
const NullishSchema = LabelSchema.nullish();

it.each([null, undefined, "label", 42])("preserves the validation result for %j", (value) => {
  expect(NullishSchema.safeParse(value)).toEqual(ExplicitSchema.safeParse(value));
});

it("preserves the wrapper type and JSON schema", () => {
  expectTypeOf(NullishSchema).toEqualTypeOf(ExplicitSchema);
  expect(z.toJSONSchema(NullishSchema)).toEqual(z.toJSONSchema(ExplicitSchema));
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-zod-nullish"])).resolves.toBeGreaterThan(0);
});
