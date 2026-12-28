import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import rule from "../../src/rules/prefer-zod-discriminated-union.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "prefer-zod-discriminated-union-"));
writeFileSync(join(root, "values.ts"), "import { z } from 'zod';\nexport const FixedSchema = z.object({ source: z.literal('fixed') });\n");

const error = { messageId: "reuseTag" } as const;
const fixed = "import { z } from 'zod'; const Fixed = z.object({ source: z.literal('fixed') });";
const live = "z.object({ source: z.literal('live') })";
const factory = `${fixed} const build = () => ${live};`;

ruleTester().run("prefer-zod-discriminated-union", rule, {
  valid: [
    "import { z } from 'zod'; z.union([z.object({ name: z.string() }), z.object({ id: z.number() })]);",
    "import { z } from 'zod'; z.union([z.object({ tag: z.literal(1).optional() }), z.object({ tag: z.literal(2) })]);",
    "import { z } from 'zod'; z.union([z.object({ tag: z.literal(1) }), z.object({ tag: z.literal(1) })]);",
    "import { z } from 'zod'; function f(z: Schema) { return z.union([z.object({ tag: z.literal(1) }), z.object({ tag: z.literal(2) })]); }",
    "import { z } from 'zod'; z.union([z.object({ language: z.enum(['en', 'ar']) }), z.object({ language: z.enum(['en', 'ar']) })]);",
    "import { z } from 'zod'; z.union([z.object({ tag: z.literal(1) }), makeSchema(2)]);",
    `${fixed} const build = (tag: string) => z.object({ source: z.literal(tag) }); z.union([Fixed, build('live')]);`,
    `${fixed} const build = () => z.object({ source: z.enum(['live', 'fixed']) }); z.union([Fixed, build()]);`,
    `${fixed} const build = () => z.object({ source: z.literal('live').optional() }); z.union([Fixed, build()]);`,
    `${fixed} const build = () => z.string().transform(() => ({ source: 'live' })); z.union([Fixed, build()]);`,
    `${fixed} const build = () => ${live}; z.union([Fixed, build().extend({ source: z.literal('fixed') })]);`,
    `${fixed} const build = () => ${live}; function f(build: () => typeof Fixed) { return z.union([Fixed, build()]); }`,
    `${fixed} const build = (z: Other) => ${live}; z.union([Fixed, build(other)]);`,
    `${fixed} function build() { return ${live}; } build = () => Fixed; z.union([Fixed, build()]);`,
    `${fixed} function build(flag: boolean) { if (flag) return Fixed; return ${live}; } z.union([Fixed, build(flag)]);`,
    `${fixed} const build = async () => ${live}; z.union([Fixed, build()]);`,
    `${fixed} function* build() { return ${live}; } z.union([Fixed, build()]);`,
    `${fixed} function build() { return build(); } z.union([Fixed, build()]);`,
    `${factory} const result = z.union([Fixed, build()]).safeParse(input);
      if (!result.success) result.error.issues.flatMap(issue => issue.code === 'invalid_union' ? issue.errors : []);`,
    `${factory} (z.union([Fixed, build()])!).parse(input);`,
    `${factory} const branches = z.union([Fixed, build()]).options;`,
    `${factory} z.safeParse(z.union([Fixed, build()]), input);`,
    `${fixed} import { z as old } from 'zod/v3'; const build = () => old.object({ source: old.literal('live') }).transform(Boolean); z.union([Fixed, build()]);`,
    `${fixed} import { union } from 'zod/v3'; const build = () => ${live}; union([Fixed, build()]);`,
    "import { z } from 'zod/v3'; const build = () => z.object({ source: z.literal('live') }).refine(Boolean); z.union([z.object({ source: z.literal('fixed') }), build()]);",
  ],
  invalid: [
    {
      code: `${factory} const Schema = z.object({ config: z.union([Fixed, build()]).optional() });`,
      output: null,
      errors: [{ messageId: "factoryTag", data: { tag: "source" }, suggestions: [] }],
    },
    {
      code: `${factory} const Schema = z.array(z.union([Fixed, build()]));`,
      output: null,
      errors: [{ messageId: "factoryTag", data: { tag: "source" }, suggestions: [] }],
    },
    {
      code: `${fixed} z.union([Fixed, ${live}]).safeParse(input);`,
      output: null,
      errors: [{ ...error, suggestions: [{ messageId: "reuseTag", output: `${fixed} z.discriminatedUnion("source", [Fixed, ${live}]).safeParse(input);` }] }],
    },
    {
      code: `${fixed}
        type Live<T> = { source: 'live'; type: T; note?: string };
        const build = <T extends string>(type: T): z.ZodType<Live<T>> =>
          z.object({ source: z.literal('live'), type: z.literal(type), note: z.string().optional() })
            .transform(({ note, ...rest }) => note === undefined ? rest : { ...rest, note });
        z.union([Fixed, build('text')]);`,
      output: null,
      errors: [{ messageId: "factoryTag", data: { tag: "source" }, suggestions: [] }],
    },
    {
      code: `${fixed} import { z as old } from 'zod/v3'; const legacy = old.string();
        function build() { return ${live}; }
        const alias = build;
        const Live = alias().extend({ id: z.string() });
        z.union([Live, Fixed]);`,
      output: null,
      errors: [{ messageId: "factoryTag", data: { tag: "source" }, suggestions: [] }],
    },
    {
      code: `import { object, literal, union } from 'zod/v4';
        const build = function () { return object({ active: literal(true) }); };
        union([object({ active: literal(false) }), build()]);`,
      output: null,
      errors: [{ messageId: "factoryTag", data: { tag: "active" }, suggestions: [] }],
    },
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
