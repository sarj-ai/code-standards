import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-throwing-parse-in-hono-handler.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const HEAD = 'import { Hono, type Context } from "hono";\nimport { z } from "zod";\nimport { BodySchema, LinkIdSchema } from "./schemas.js";\nconst app = new Hono();\n';
const handler = (body: string): string => `${HEAD}app.post("/x/:id", async (c) => { ${body} });`;
const parsing = (schema: string, value: string): string => handler(`return c.json(${schema}.parse(${value}));`);
const report = { messageId: "throwingParse" as const, data: { method: "parse" } };

ruleTester().run("no-throwing-parse-in-hono-handler", rule, withDefaults({ filename: "src/routes.ts" }, {
  valid: [
    { name: "safeParse", code: handler("const body = BodySchema.safeParse(await c.req.json()); return c.json({}, body.success ? 200 : 400);") },
    { name: "a parse the handler catches", code: handler("try { return c.json(BodySchema.parse(await c.req.json())); } catch { return c.json({}, 400); }") },
    { name: "a schema with a fallback", code: `${HEAD}const LimitSchema = z.coerce.number().int().catch(20);\napp.get("/", (c) => c.json(LimitSchema.parse(c.req.query("limit"))));` },
    { name: "a fallback added at the call", code: parsing("BodySchema.catch({})", "await c.req.json()") },
    { name: "a query object of optional strings", code: parsing("z.object({ name: z.string().optional(), tag: z.string().default('') })", "c.req.query()") },
    { name: "query fields with fallbacks", code: parsing("z.object({ page: z.coerce.number().catch(1) })", "c.req.query()") },
    { name: "a path parameter is always text", code: parsing("z.string()", 'c.req.param("id")') },
    { name: "a described schema of an OpenAPI router", code: 'import { OpenAPIHono, z } from "@hono/zod-openapi";\nconst app = new OpenAPIHono(); app.get("/:id", (c) => c.json(z.string().openapi({ example: "a" }).parse(c.req.param("id"))));' },
    { name: "a header with a text fallback", code: parsing("z.string().trim()", 'c.req.header("x-name") ?? ""') },
    { name: "an accepting schema", code: parsing("z.unknown()", "await c.req.json()") },
    { name: "a response checked before it is sent", code: parsing("BodySchema", "await load()") },
    { name: "data the router has validated", code: parsing("BodySchema", 'c.req.valid("json")') },
    { name: "a parser that is not a schema", code: `${HEAD}import { parse } from "hono/utils/cookie"; import qs from "qs";\napp.get("/", (c) => c.json([qs.parse(c.req.query("q")), parse(c.req.header("cookie") ?? ""), Date.parse(c.req.query("at"))]));` },
    { name: "a schema of unknown origin", code: handler("const schema = pick(); return c.json(schema.parse(await c.req.json()));") },
    { name: "a caught parseAsync", code: handler("return c.json(await BodySchema.parseAsync(await c.req.json()).catch(() => null));") },
    { name: "a helper whose caller may catch", code: `${HEAD}async function readBody(c: Context) { return BodySchema.parse(await c.req.json()); }` },
    { name: "a context from another router", code: 'import { Router } from "other";\nimport { Hono } from "hono";\nimport { BodySchema } from "./schemas.js";\nconst app = new Router(); app.post("/", async (c) => c.json(BodySchema.parse(await c.req.json())));' },
    { name: "a file that converts ZodError", code: `${HEAD}app.onError((error, c) => c.json({}, error instanceof z.ZodError ? 400 : 500));\napp.post("/", async (c) => c.json(BodySchema.parse(await c.req.json())));` },
    { name: "a test server", filename: "src/routes.test.ts", code: parsing("BodySchema", "await c.req.json()") },
  ],
  invalid: [
    { name: "a JSON body", code: parsing("BodySchema", "await c.req.json()"), errors: [report] },
    { name: "a JSON body with a fallback for broken JSON", code: parsing("BodySchema", "await c.req.json().catch(() => null)"), errors: [report] },
    { name: "a form held in a constant", code: handler("const form = await c.req.parseBody(); return c.json(BodySchema.parse(form));"), errors: [report] },
    { name: "a query object with a limited string", code: `${HEAD}const QuerySchema = z.object({ name: z.string().max(100).optional() });\napp.get("/", (c) => c.json(QuerySchema.parse(c.req.query())));`, errors: [report] },
    { name: "a query object with an imported field", code: parsing("z.object({ id: LinkIdSchema.optional() })", "c.req.query()"), errors: [report] },
    { name: "a strict query object", code: parsing("z.strictObject({ name: z.string().optional() })", "c.req.query()"), errors: [report] },
    { name: "a query value that may be absent", code: parsing("z.string()", 'c.req.query("q")'), errors: [report] },
    { name: "fallback fields do not accept a body that is no object", code: parsing("z.object({ page: z.number().catch(1) })", "await c.req.json()"), errors: [report] },
    { name: "a path parameter", code: parsing("z.uuid()", 'c.req.param("id")'), errors: [report] },
    { name: "parameters in an object literal", code: parsing("z.object({ id: z.uuid() })", '{ id: c.req.param("id") }'), errors: [report] },
    { name: "an extended import", code: parsing("BodySchema.partial()", "await c.req.json()"), errors: [report] },
    { name: "a prefixed schema name", code: `import { ZBody } from "./schemas.js";\n${parsing("ZBody", "await c.req.json()")}`, errors: [report] },
    { name: "parseAsync", code: handler("return c.json(await BodySchema.parseAsync(await c.req.json()));"), errors: [{ messageId: "throwingParse", data: { method: "parseAsync" } }] },
    { name: "a try without a catch", code: handler("try { return c.json(BodySchema.parse(await c.req.json())); } finally { done(); }"), errors: [report] },
    { name: "a parse in the catch block", code: handler("try { await load(); } catch { return c.json(BodySchema.parse(await c.req.json())); }"), errors: [report] },
    { name: "a handler method typed with the context", code: `${HEAD}class Routes { async #create(c: Context<Env>): Promise<Response> { return c.json(BodySchema.parse(await c.req.json())); } }`, errors: [report] },
    { name: "an OpenAPI router", code: 'import { OpenAPIHono } from "@hono/zod-openapi";\nimport { BodySchema } from "./schemas.js";\nconst app = new OpenAPIHono(); app.openapi(CreateRoute, async (c) => c.json(BodySchema.parse(await c.req.json()), 200));', errors: [report] },
    { name: "the z of an OpenAPI router", code: 'import { OpenAPIHono, z } from "@hono/zod-openapi";\nconst QuerySchema = z.object({ name: z.string().max(100) });\nconst app = new OpenAPIHono(); app.get("/", (c) => c.json(QuerySchema.parse(c.req.query())));', errors: [report] },
    { name: "an onError that answers 500", code: `${HEAD}app.onError((_error, c) => c.text("Failed", 500));\napp.post("/", async (c) => c.json(BodySchema.parse(await c.req.json())));`, errors: [report] },
    { name: "a file that only names the error type", code: `${parsing("BodySchema", "await c.req.json()")}\nfunction problem(error: z.ZodError): string { return error.issues[0]?.message ?? ""; }`, errors: [report] },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-throwing-parse-in-hono-handler"])).resolves.toBeGreaterThan(0);
});
