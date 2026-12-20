import { PREFER_STRICT_REQUEST_SCHEMA_DOCUMENTATION as DOCS } from "../../src/docs/prefer-strict-request-schema.js";
import rule from "../../src/rules/prefer-strict-request-schema.js";
import { ruleTester } from "./_tester.js";

const [strict, strip] = DOCS.examples;
const error = { messageId: "stripRequest" } as const;

ruleTester().run("prefer-strict-request-schema", rule, {
  valid: [
    strict.files[0].source,
    "import { z } from 'zod'; const A = z.object({ a: z.string() }); const B = z.object({ b: z.string() }); export const routes = [{ request: { query: A } }, { request: { params: B } }];",
    "import { z } from 'zod'; const A = z.strictObject({ a: z.string() }); const Reply = z.object({ b: z.string() }); export const route = { request: { query: A }, responses: { 200: { content: { 'application/json': { schema: Reply } } } } };",
    "import { z } from 'zod'; const A = z.strictObject({ a: z.string() }); const B = z.looseObject({ b: z.string() }); export const routes = [{ request: { query: A } }, { request: { query: B } }];",
    "import { z } from 'zod'; const A = z.strictObject({ a: z.string() }); const B = z.object({ b: z.string() }); export const routes = [{ request: { query: A } }, { request: { query: B } }];",
    "import { z } from 'zod'; const A = z.strictObject({ a: z.string() }); const B = z.object({ b: z.string() }).safeExtend({ c: z.string() }); export const routes = [{ request: { query: A } }, { request: { query: B } }];",
    "import { z } from 'zod'; const A = z.strictObject({ a: z.string() }); const B = z.strictObject({ b: z.string() }).safeExtend({ c: z.string().optional() }); export const routes = [{ request: { query: A } }, { request: { query: B } }];",
    { filename: "src/router.test.ts", code: strip.files[0].source },
  ],
  invalid: [
    { code: strip.files[0].source, errors: [error] },
    { code: "import { z } from 'zod'; const A = z.object({ a: z.string() }).strict(); const B = z.object({ b: z.string().default('') }); app.get('/a', zValidator('query', A)); app.post('/b', zValidator('json', B));", errors: [error] },
    { code: "import { z } from 'zod'; const A = z.strictObject({ a: z.string() }); const B = z.object({ b: z.string() }).safeExtend({ c: z.string().optional() }); export const routes = [{ request: { query: A } }, { request: { query: B } }];", errors: [error] },
    { code: "import { z } from 'zod'; const A = z.strictObject({ a: z.string() }); const B = z.object({ b: z.optional(z.string()) }); export const routes = [{ request: { query: A } }, { request: { query: B } }];", errors: [error] },
    { code: "import { object, prefault, strictObject, string } from 'zod/v4'; const A = strictObject({ a: string() }); const B = object({ b: prefault(string(), 'x') }); export const routes = [{ request: { query: A } }, { request: { query: B } }];", errors: [error] },
  ],
});
