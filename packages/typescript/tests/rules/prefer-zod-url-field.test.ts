// vitest: shared-module-graph
import rule from "../../src/rules/prefer-zod-url-field.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-zod-url-field", rule, {
  valid: [
    "import { z } from 'zod';\nconst WebhookSchema = z.object({ callbackUrl: z.httpUrl() });\n",
    { name: "Zod 3 format", code: "import { z } from 'zod/v3'; const S = z.object({ callbackUrl: z.string().url().optional() });" },
    { name: "relative paths and regex", code: "import { z } from 'zod'; const S = z.object({ statusUrl: StatusPathSchema, assetUri: z.string().regex(/^gs:/u) });" },
    { name: "special wire protocols", code: "import { z } from 'zod'; const S = z.object({ redirectUrl: z.string(), oauth_redirect_uri: z.string(), databaseUrl: z.string(), sql_uri: z.string(), curl: z.string() });" },
    { name: "shadowed constructor", code: "import { z } from 'zod'; function make(z) { return z.object({ url: z.string() }); }" },
    { name: "later spread overrides the field", code: "import { z } from 'zod'; const S = z.object({ url: z.string(), ...urlFields });" },
    { name: "standalone wrapper around validated URL or branded string", code: "import { z } from 'zod/v4'; const S = z.object({ callbackUrl: z.optional(z.url()), assetUrl: z.nullable(z.string()).brand<'Url'>() });" },
  ],
  invalid: [
    { code: "import { z } from 'zod';\nconst WebhookSchema = z.object({ callbackUrl: z.string().min(1) });\n", errors: [{"messageId":"urlField"}] },
    { name: "named imports and quoted field", code: "import { strictObject, string as text } from 'zod/v4'; const S = strictObject({ 'service_uri': text().nullable() });", errors: [{ messageId: "urlField" }] },
    { name: "unconstrained resource URL", code: "import z from 'zod'; const S = z.object({ downloadURL: z.string().trim().optional() });", errors: [{ messageId: "urlField" }] },
    { name: "extended schema and coerced URL string", code: "import { z } from 'zod'; const Base = z.object({ id: z.uuid() }); const S = Base.extend({ webhookUrl: z.string(), assetUrl: z.coerce.string() });", errors: [{ messageId: "urlField" }, { messageId: "urlField" }] },
    { name: "safeExtend URL field", code: "import { z } from 'zod/v4'; const Base = z.strictObject({ id: z.uuid() }); const S = Base.safeExtend({ iconUrl: z.string().min(1) });", errors: [{ messageId: "urlField" }] },
    { name: "standalone wrapped plain URL strings", code: "import { z } from 'zod/v4'; const S = z.object({ callbackUrl: z.optional(z.string().trim()), avatarUrl: z.nullish(z.string()) });", errors: [{ messageId: "urlField" }, { messageId: "urlField" }] },
    { name: "normalized plain URL string", code: "import { z } from 'zod/v4'; const S = z.object({ callbackUrl: z.string().trim().normalize() });", errors: [{ messageId: "urlField" }] },
  ],
});
