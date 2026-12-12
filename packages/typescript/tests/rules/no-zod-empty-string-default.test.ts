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
  ],
});
