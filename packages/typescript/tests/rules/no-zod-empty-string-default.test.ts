// vitest: shared-module-graph
import rule from "../../src/rules/no-zod-empty-string-default.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-zod-empty-string-default", rule, {
  valid: [
    "import { z } from 'zod';\nexport const ConfigSchema = z.object({ webhookSecret: z.string().min(1).optional() });\n",
    { name: "meaningful non-empty default", code: "import { z } from 'zod'; const S = z.object({ locale: z.string().default('en-US') });" },
    { name: "nullable without empty sentinel", code: "import { z } from 'zod'; const S = z.object({ note: z.string().nullable() });" },
    { name: "non-zod builder", code: "import { builder } from './builder.js'; const S = builder.string().default('');" },
    { name: "shadowed z binding", code: "import { z } from 'zod'; function build(z) { return z.string().default(''); }" },
    { name: "transformed chain", code: "import { z } from 'zod'; const S = z.string().transform((v) => v.trim()).default('');" },
    { name: "generated file", filename: "src/config.generated.ts", code: "import { z } from 'zod'; const S = z.string().default('');" },
    { name: "test file", filename: "tests/config.test.ts", code: "import { z } from 'zod'; const S = z.string().default('');" },
    {
      name: "empty default consumed by a transform",
      code: "import { z } from 'zod'; const S = z.string().optional().default('').transform((raw) => raw.split(',').filter(Boolean));",
    },
    {
      name: "empty default consumed by a transform after a refinement",
      code: "import { z } from 'zod'; const S = z.string().optional().default('').refine((v) => v === '' || v.length === 8).transform((v) => (v === '' ? null : v));",
    },
    { name: "empty default consumed by a pipe", code: "import { z } from 'zod'; const S = z.string().default('').pipe(z.string().max(10));" },
    { name: "regex declares empty legal", code: "import { z } from 'zod'; const S = z.object({ basePath: z.string().regex(/^(?:\\/[0-9]{1,7})?$/u).default('') });" },
    { name: "explicit empty literal union", code: "import { z } from 'zod'; const S = z.union([z.literal(''), z.uuid()]).optional().default('');" },
    { name: "non-format factory", code: "import { z } from 'zod'; const S = z.enum(['', 'a']).default('');" },
    { name: "type-only zod import", code: "import type { z } from 'zod'; const S = z.email().default('');" },
    { name: "wrapped empty default consumed by transform", code: "import { z } from 'zod/v4'; const S = z.optional(z.string()).default('').transform((v) => v || null);" },
  ],
  invalid: [
    {
      name: "optional string with empty default",
      code: "import { z } from 'zod';\nexport const ConfigSchema = z.object({ webhookSecret: z.string().optional().default('') });\n",
      errors: [{ messageId: "noZodEmptyStringDefault" }],
    },
    {
      name: "direct empty double-quoted default",
      code: 'import { z } from "zod"; const S = z.object({ label: z.string().default("") });',
      errors: [{ messageId: "noZodEmptyStringDefault" }],
    },
    {
      name: "nullable string with empty default",
      code: "import { z } from 'zod'; const S = z.object({ bio: z.string().max(200).nullable().default('') });",
      errors: [{ messageId: "noZodEmptyStringDefault" }],
    },
    {
      name: "coerce string with empty template default",
      code: "import { z } from 'zod/v4'; const S = z.coerce.string().default(``);",
      errors: [{ messageId: "noZodEmptyStringDefault" }],
    },
    {
      name: "named string import",
      code: "import { string as text } from 'zod'; const S = text().default('');",
      errors: [{ messageId: "noZodEmptyStringDefault" }],
    },
    {
      name: "regex that rejects empty",
      code: "import { z } from 'zod'; const S = z.string().regex(/^C[A-Z0-9]+$/u).optional().default('');",
      errors: [{ messageId: "noZodEmptyStringDefault" }],
    },
    {
      name: "refined default whose sentinel escapes",
      code: "import { z } from 'zod'; const S = z.string().optional().default('').refine((v) => v.length < 64);",
      errors: [{ messageId: "noZodEmptyStringDefault" }],
    },
    {
      name: "object transform does not hide a field default",
      code: "import { z } from 'zod'; const S = z.object({ id: z.string().default('') }).transform((v) => v.id);",
      errors: [{ messageId: "noZodEmptyStringDefault" }],
    },
    {
      name: "email format with empty default",
      code: "import { z } from 'zod'; const S = z.object({ adminSubject: z.email().optional().default('') });",
      errors: [{ messageId: "noZodEmptyFormatDefault", data: { factory: "email" } }],
    },
    {
      name: "url, uuid and iso formats with empty default",
      code: "import { z } from 'zod'; const S = z.object({ a: z.url().default(''), b: z.uuid().default(\"\"), c: z.iso.datetime().nullable().default('') });",
      errors: [
        { messageId: "noZodEmptyFormatDefault", data: { factory: "url" } },
        { messageId: "noZodEmptyFormatDefault", data: { factory: "uuid" } },
        { messageId: "noZodEmptyFormatDefault", data: { factory: "iso.datetime" } },
      ],
    },
    {
      name: "prefault empty string and additional Zod v4 string formats",
      code: "import { z } from 'zod'; const S = z.object({ note: z.string().prefault(''), id: z.ulid().default(''), host: z.hostname().prefault(''), phone: z.e164().default('') });",
      errors: [
        { messageId: "noZodEmptyStringDefault" },
        { messageId: "noZodEmptyFormatDefault", data: { factory: "ulid" } },
        { messageId: "noZodEmptyFormatDefault", data: { factory: "hostname" } },
        { messageId: "noZodEmptyFormatDefault", data: { factory: "e164" } },
      ],
    },
    {
      name: "standalone wrapped strings and uuidv4/uuidv7/mac formats with empty default",
      code: "import { z } from 'zod/v4'; const S = z.object({ note: z.optional(z.string()).default(''), email: z.nullable(z.email()).prefault(''), id: z.uuidv7().default(''), mac: z.mac().default('') });",
      errors: [
        { messageId: "noZodEmptyStringDefault" },
        { messageId: "noZodEmptyFormatDefault", data: { factory: "email" } },
        { messageId: "noZodEmptyFormatDefault", data: { factory: "uuidv7" } },
        { messageId: "noZodEmptyFormatDefault", data: { factory: "mac" } },
      ],
    },
    {
      name: "standalone Zod v4 prefault with empty string",
      code: 'import { z, prefault, email } from "zod/v4"; const S = z.object({ a: z.prefault(z.string(), ""), b: prefault(email(), "") });',
      errors: [
        { messageId: "noZodEmptyStringDefault" },
        { messageId: "noZodEmptyFormatDefault", data: { factory: "email" } },
      ],
    },
  ],
});
