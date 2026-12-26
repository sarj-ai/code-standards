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
    { name: "validated email list", code: "import { z } from 'zod'; const S = z.object({ emails: z.array(z.email()).max(50), teamEmails: z.array(EmailSchema), recipientEmails: z.email().array() });" },
    { name: "plural plain string is a delimited value, not a list", code: "import { z } from 'zod'; const S = z.object({ HOST_EMAILS: z.string().optional() });" },
    { name: "uppercase word ending in EMAIL without separator", code: "import { z } from 'zod'; const S = z.object({ VOICEMAIL: z.string() });" },
    { name: "email address object wrapper", code: "import { z } from 'zod'; const S = z.object({ primaryEmailAddress: z.object({ value: z.string() }) });" },
    { name: "extension with validated email", code: "import { z } from 'zod'; const S = Base.extend({ email: z.email().optional() });" },
    { name: "refined list elements", code: "import { z } from 'zod'; const S = z.object({ emails: z.array(z.string().regex(/@/u)) });" },
    { name: "no zod import", code: "const S = v.object({ emails: v.array(v.string()) });" },
    { name: "standalone wrapper with validated email or brand", code: "import { z } from 'zod/v4'; const S = z.object({ email: z.optional(z.email()), contactEmail: z.nullable(z.string()).brand<'Email'>(), emails: z.optional(z.set(z.email())) });" },
    { name: "Zod Mini format, pattern, opaque or spread check", code: "import * as z from 'zod/mini'; const S = z.object({ email: z.string().check(z.trim(), z.email()), contactEmail: z.string().check(z.regex(/@/u)), actorEmail: z.string().check(addressCheck), ownerEmail: z.string().check(...checks), emails: z.array(z.string().check(z.email())).check(z.minLength(1)) });" },
    { name: "Zod Mini extension with a validated email", code: "import * as z from 'zod/mini'; const S = z.extend(Base, { email: z.email() });" },
    { name: "extend helper from another library", code: "import * as z from 'zod/mini'; import { extend } from 'lodash'; const S = extend(Base, { email: z.string() });" },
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
    { name: "plain email list", code: "import { z } from 'zod'; const S = z.object({ emails: z.array(z.string()).min(1).max(50) });", errors: [{ messageId: "preferZodEmailList" }] },
    { name: "camel and snake email lists", code: "import { z } from 'zod'; const S = z.object({ excludedEmails: z.array(z.string().min(1)).optional(), cc_emails: z.string().array() });", errors: [{ messageId: "preferZodEmailList" }, { messageId: "preferZodEmailList" }] },
    { name: "email address suffix", code: "import { z } from 'zod'; const S = z.object({ email_address: z.string().nullish(), contactEmailAddress: z.string(), BILLING_EMAIL_ADDRESS: z.string() });", errors: [{ messageId: "preferZodEmailField" }, { messageId: "preferZodEmailField" }, { messageId: "preferZodEmailField" }] },
    { name: "extend shape", code: "import { z } from 'zod'; const S = Base.extend({ email: z.string().optional() });", errors: [{ messageId: "preferZodEmailField" }] },
    { name: "standalone wrapper around plain email", code: "import { z } from 'zod/v4'; const S = z.object({ email: z.optional(z.string().trim()), backupEmail: z.nullish(z.string()) });", errors: [{ messageId: "preferZodEmailField" }, { messageId: "preferZodEmailField" }] },
    { name: "set and wrapped email lists", code: "import { z } from 'zod/v4'; const S = z.object({ emails: z.set(z.string()), ccEmails: z.optional(z.array(z.nullable(z.string()))) });", errors: [{ messageId: "preferZodEmailList" }, { messageId: "preferZodEmailList" }] },
    { name: "normalized email string and sized email set", code: "import { z } from 'zod/v4'; const S = z.object({ email: z.string().trim().normalize(), emails: z.set(z.string()).size(2) });", errors: [{ messageId: "preferZodEmailField" }, { messageId: "preferZodEmailList" }] },
    { name: "Zod Mini length and trim checks", code: "import * as z from 'zod/mini'; const S = z.object({ email: z.string().check(z.trim(), z.minLength(1), z.maxLength(320)), backupEmail: z.nullable(z.string().check(z.toLowerCase())) });", errors: [{ messageId: "preferZodEmailField" }, { messageId: "preferZodEmailField" }] },
    { name: "Zod Mini email lists", code: "import * as z from 'zod/mini'; const S = z.object({ emails: z.array(z.string().check(z.minLength(1))).check(z.maxLength(50)), ccEmails: z.set(z.string()).check(z.minSize(1)) });", errors: [{ messageId: "preferZodEmailList" }, { messageId: "preferZodEmailList" }] },
    { name: "Zod Mini extension", code: "import * as z from 'zod/mini'; const S = z.extend(Base, { email: z.string() }); const T = z.safeExtend(Base, { email: z.string() });", errors: [{ messageId: "preferZodEmailField" }, { messageId: "preferZodEmailField" }] },
  ],
});
