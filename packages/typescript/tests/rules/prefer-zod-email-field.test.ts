// vitest: shared-module-graph
import rule from "../../src/rules/prefer-zod-email-field.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-zod-email-field", rule, {
  valid: [
    "import { z } from 'zod';\nexport const InviteSchema = z.object({ email: z.email() });\n",
    { name: "Zod 3 email format", code: "import { z } from 'zod/v3'; const S = z.object({ email: z.string().email().optional() });" },
    { name: "piped email schema", code: "import { z } from 'zod'; const S = z.object({ email: z.string().trim().pipe(z.email()) });" },
    { name: "named email schema", code: "import { z } from 'zod'; const S = z.object({ actorEmail: UserEmailSchema });" },
    { name: "non-address email fields", code: "import { z } from 'zod'; const S = z.object({ emailBody: z.string(), emailSubject: z.string(), emailTemplate: z.string(), emailDomain: z.string(), emailHtml: z.string(), emailText: z.string() });" },
    { name: "boolean email flag", code: "import { z } from 'zod'; const S = z.object({ sendEmail: z.boolean() });" },
    { name: "regex or branded email", code: "import { z } from 'zod'; const S = z.object({ email: z.string().regex(/@/u), contactEmail: z.string().brand<'Email'>() });" },
    { name: "shadowed z binding", code: "import { z } from 'zod'; function build(z) { return z.object({ email: z.string() }); }" },
    { name: "test file", filename: "tests/schema.test.ts", code: "import { z } from 'zod'; const S = z.object({ email: z.string() });" },
  ],
  invalid: [
    {
      code: "import { z } from 'zod';\nexport const InviteSchema = z.object({ email: z.string().min(1) });\n",
      errors: [{ messageId: "preferZodEmailField" }],
    },
    {
      name: "snake case optional email",
      code: "import { z } from 'zod'; const S = z.strictObject({ actor_email: z.string().min(1).optional() });",
      errors: [{ messageId: "preferZodEmailField" }],
    },
    {
      name: "camelCase nullable email with trim",
      code: "import { z } from 'zod/v4'; const S = z.object({ primaryEmail: z.string().trim().max(320).nullish() });",
      errors: [{ messageId: "preferZodEmailField" }],
    },
    {
      name: "named imports and quoted key",
      code: "import { strictObject, string as text } from 'zod'; const S = strictObject({ 'contact_email': text().nullable() });",
      errors: [{ messageId: "preferZodEmailField" }],
    },
  ],
});
