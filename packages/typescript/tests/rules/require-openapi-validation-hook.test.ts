import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-openapi-validation-hook.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const IMPORT = 'import { createRoute, OpenAPIHono } from "@hono/zod-openapi";\n';
const APP = `${IMPORT}const app = new OpenAPIHono();\n`;
const READ = '(c) => c.json(list(c.req.valid("query")), 200)';
const declaring = (request: string, before = ""): string => `import { createRoute, OpenAPIHono, z } from "@hono/zod-openapi";
import { IdSchema } from "./schemas.js";
${before}
const route = createRoute({ method: "get", path: "/x/{id}", request: ${request}, responses });
const app = new OpenAPIHono();
app.openapi(route, (c) => c.json({}, 200));`;
const report = { messageId: "passHook" as const };

const PACKAGES = mkdtempSync(join(tmpdir(), "openapi-hook-"));
afterAll(() => { rmSync(PACKAGES, { recursive: true, force: true }); });

function packageWith(name: string, file: string, source: string): string {
  const root = join(PACKAGES, name);
  mkdirSync(join(root, "src"), { recursive: true });
  writeFileSync(join(root, "package.json"), "{}");
  writeFileSync(join(root, "src", file), source);
  return join(root, "src", "routes.ts");
}

const PLAIN = packageWith("plain", "app.ts", "export const LINE = /\\u2028/u;");
const HOOKED_PARENT = packageWith("hooked", "app.ts", 'new OpenAPIHono({ defaultHook }).route("/", routes);');
const PLAIN_PARENT = packageWith("plain-parent", "app.ts", "export const app = new OpenAPIHono<Env>();");
const RENAMED_PARENT = packageWith("renamed-parent", "app.ts", 'import { OpenAPIHono as App } from "@hono/zod-openapi";\nexport const app = new App();');
const OUTSIDE_ROUTER = packageWith("outside-router", "app.ts", "export const app = createServiceApp();");
const HOOK_IN_TEST = packageWith("test-only", "app.test.ts", "new OpenAPIHono({ defaultHook });");

ruleTester().run("require-openapi-validation-hook", rule, withDefaults({ filename: PLAIN }, {
  valid: [
    { name: "a hook for this route", code: `${APP}app.openapi(route, ${READ}, invalidQuery);` },
    { name: "a default hook", code: `${IMPORT}const app = new OpenAPIHono({ defaultHook: invalidRequest });\napp.openapi(route, ${READ});` },
    { name: "a default hook set later", code: `${APP}app.defaultHook = invalidRequest;\napp.openapi(route, ${READ});` },
    { name: "options from elsewhere", code: `${IMPORT}const app = new OpenAPIHono(options);\napp.openapi(route, ${READ});` },
    { name: "options with a spread", code: `${IMPORT}const app = new OpenAPIHono({ ...options, strict: false });\napp.openapi(route, ${READ});` },
    { name: "a router that another package makes", filename: OUTSIDE_ROUTER, code: `import { type OpenAPIHono } from "@hono/zod-openapi";\nexport function register(routes: OpenAPIHono<Env>) { routes.openapi(route, ${READ}); }` },
    { name: "a parent router in the package has the hook", filename: HOOKED_PARENT, code: `${APP}app.openapi(route, ${READ});` },
    { name: "a router from a factory", code: `${IMPORT}const app = createRouter();\napp.openapi(route, ${READ});` },
    { name: "a handler that reads no validated data", code: `${APP}app.openapi(route, (c) => c.json({}, 200));` },
    { name: "a plain path parameter cannot fail", code: `${APP}app.openapi(route, (c) => c.json(find(c.req.valid("param").id), 200));` },
    { name: "a declared plain path parameter", code: declaring('{ params: z.object({ id: z.string().openapi({ example: "a" }) }) }') },
    { name: "a path parameter is never empty", code: declaring("{ params: z.strictObject({ id: z.string().min(1), slug: z.string().nonempty() }) }") },
    { name: "a path parameter with a fallback", code: declaring("{ params: z.object({ id: z.coerce.number().catch(1) }) }") },
    { name: "an imported parameter schema may be a plain string", code: declaring("{ params: z.object({ id: IdSchema }) }") },
    { name: "a parameter from a helper that adds no check", code: declaring("{ params: z.object({ id: resourceId() }) }", "const resourceId = () => z.string().describe('id');") },
    { name: "a helper that builds itself", code: declaring("{ params: node() }", "function node() { return z.object({ id: node() }); }") },
    { name: "an optional header and cookie", code: declaring('{ headers: z.object({ "x-trace": z.string().optional() }), cookies: z.object({ lang: z.string().default("en") }) }') },
    { name: "a hook for a limited path parameter", code: declaring("{ params: z.object({ id: z.uuid() }) }").replace("200));", "200), invalidRequest);") },
    ...[
      "z.union([z.string(), z.number()])", "z.string().pipe(NameSchema)", "z.lazy(() => z.string())", "z.string().register(registry, {})",
      "z.string().max(3).or(z.string())",
    ].map((id) => ({ name: `a parameter that may accept everything: ${id}`, code: declaring(`{ params: z.object({ id: ${id} }) }`) })),
    ...[
      'z.object({ "x-t": z.string() }).partial()', 'z.object({ "x-t": z.optional(z.string()) })', "z.record(z.string(), z.string())",
      'z.object({ "x-t": z.string().min(0).optional() })', "z.object(CommonHeaders)", "HeadersSchema",
    ].map((headers) => ({ name: `headers that may accept everything: ${headers}`, code: declaring(`{ headers: ${headers} }`) })),
    { name: "a strict object of plain parameters", code: declaring("{ params: z.object({ id: z.string() }).strict() }") },
    ...["/x/:id{[0-9]+}", "/x/{id}{[0-9]+}", "/x/:report-id{[0-9]+}"].map((path) => ({
      name: `a pattern in the path that enforces the schema: ${path}`,
      code: declaring("{ params: z.object({ id: z.coerce.number() }) }").replace("/x/{id}", path),
    })),
    { name: "a handler and hook in a spread", code: declaring("{ params: z.object({ id: z.uuid() }) }").replace("(c) => c.json({}, 200)", "...handlerAndHook") },
    { name: "a request that a later spread may replace", code: `${APP}const route = createRoute({ path: "/{id}", request: { params: z.object({ id: z.uuid() }) }, ...shared });\napp.openapi(route, (c) => c.json({}, 200));` },
    { name: "a route object from elsewhere", code: `${APP}app.openapi(routes.detail, (c) => c.json(find(c.req.valid("param").id), 200));` },
    { name: "the library's answer is documented", code: `${APP}const Invalid = z.object({ success: z.literal(false), error: Issues });\napp.openapi(route, ${READ});` },
    { name: "constants defined through each other", code: `${IMPORT}const first = second.use(log);\nconst second = first.use(log);\nfirst.openapi(route, ${READ});` },
    { name: "arguments in a spread", code: `${APP}app.openapi(...registration, ${READ});` },
    { name: "another context's data", code: `${APP}app.openapi(route, () => run((c) => c.req.valid("query")));` },
    { name: "a plain Hono route", code: `${APP}app.get("/x", validator, ${READ});` },
    { name: "the same class from another library", code: `import { OpenAPIHono } from "other-router";\nconst app = new OpenAPIHono();\napp.openapi(route, ${READ});` },
    { name: "a test app", filename: join(PACKAGES, "plain", "src", "routes.test.ts"), code: `${APP}app.openapi(route, ${READ});` },
  ],
  invalid: [
    { name: "a query", code: `${APP}app.openapi(route, ${READ});`, errors: [report] },
    { name: "a JSON body read twice", code: `${APP}app.openapi(route, async (c) => { log(c.req.valid("json")); return save(c, c.req.valid("json")); });`, errors: [report] },
    { name: "a form", code: `${APP}app.openapi(route, async function (c) { return save(c, c.req.valid("form")); });`, errors: [report] },
    { name: "a read in a callback", code: `${APP}app.openapi(route, async (c) => retry(() => save(c.req.valid("json"))));`, errors: [report] },
    { name: "options without a hook", code: `${IMPORT}const app = new OpenAPIHono({ strict: false });\napp.openapi(route, ${READ});`, errors: [report] },
    { name: "a class field", code: `${IMPORT}class Reports { readonly routes: OpenAPIHono<Env>; constructor() { this.routes = new OpenAPIHono<Env>(); this.routes.openapi(route, ${READ}); } }`, errors: [report] },
    { name: "a typed parameter", filename: PLAIN_PARENT, code: `import { type OpenAPIHono } from "@hono/zod-openapi";\nfunction register(routes: OpenAPIHono<Env>) { routes.openapi(route, ${READ}); }`, errors: [report] },
    { name: "every route of a chain", code: `${IMPORT}export const app = new OpenAPIHono().openapi(first, ${READ}).openapi(second, ${READ});`, errors: [report, report] },
    { name: "a router with a base path", code: `${IMPORT}const app = new OpenAPIHono().basePath("/v1");\napp.openapi(route, ${READ});`, errors: [report] },
    { name: "a base path of another router", code: `${APP}const v1 = app.basePath("/v1");\nv1.openapi(route, ${READ});`, errors: [report] },
    { name: "an envelope with a text error", code: `${APP}const Invalid = z.object({ success: z.literal(false), error: z.string() });\napp.openapi(route, ${READ});`, errors: [report] },
    { name: "a path parameter with a format", code: declaring("{ params: z.object({ id: z.uuid() }) }"), errors: [report] },
    { name: "a path parameter with a length limit", code: declaring("{ params: ParamsSchema }", "const ParamsSchema = z.strictObject({ id: z.string().min(1).max(200) });"), errors: [report] },
    { name: "a path parameter that may be empty after a trim", code: declaring("{ params: z.object({ id: z.string().trim().min(1) }) }"), errors: [report] },
    { name: "a path in a constant", code: declaring("{ params: z.object({ id: z.uuid() }) }", 'const PATH = "/x/{id}";').replace('path: "/x/{id}"', "path: PATH"), errors: [report] },
    { name: "a number in the path", code: declaring("{ params: z.object({ id: z.coerce.number().int().positive() }) }"), errors: [report] },
    { name: "an optional header with a format", code: declaring('{ headers: z.object({ "x-id": z.uuid().optional() }) }'), errors: [report] },
    { name: "a limit from a local helper", code: declaring("{ params: z.object({ id: resourceId('Report') }) }", "const resourceId = (description: string) => z.string().max(200).meta({ description });"), errors: [report] },
    { name: "a required header", code: declaring('{ headers: z.object({ "x-secret": z.string() }) }'), errors: [report] },
    { name: "a required cookie", code: declaring("{ cookies: z.object({ session: z.string() }) }"), errors: [report] },
    { name: "a handler passed by name", code: declaring("{ params: z.object({ id: z.uuid() }) }").replace("(c) => c.json({}, 200)", "readReport"), errors: [report] },
    { name: "one report for a path parameter and a query", code: declaring("{ params: z.object({ id: z.uuid() }), query: QuerySchema }").replace("c.json({}, 200)", 'c.json(c.req.valid("query"), 200)'), errors: [report] },
    { name: "a member of a local object of routes", code: `import { createRoute, OpenAPIHono, z } from "@hono/zod-openapi";
function readRoute(route) { return createRoute({ ...route, tags: ["Reports"] }); }
export const Routes = { detail: readRoute({ method: "get", path: "/{id}", request: { params: z.object({ id: z.uuid() }) }, responses }) } as const;
const app = new OpenAPIHono();
app.openapi(Routes.detail, (c) => c.json({}, 200));`, errors: [report] },
    { name: "only the route without a hook", code: `${APP}app.openapi(first, ${READ}, invalidQuery);\napp.openapi(second, ${READ});`, errors: [{ ...report, line: 4 }] },
    { name: "a typed parameter in a package that renames the router class", filename: RENAMED_PARENT, code: `import { type OpenAPIHono } from "@hono/zod-openapi";\nexport function register(routes: OpenAPIHono<Env>) { routes.openapi(route, ${READ}); }`, errors: [report] },
    { name: "a renamed local router", code: `import { OpenAPIHono as App } from "@hono/zod-openapi";\nconst app = new App();\napp.openapi(route, ${READ});`, errors: [report] },
    { name: "a local router in a package whose other routers come from outside", filename: OUTSIDE_ROUTER, code: `${APP}app.openapi(route, ${READ});`, errors: [report] },
    { name: "a hook that only a test sets", filename: HOOK_IN_TEST, code: `${APP}app.openapi(route, ${READ});`, errors: [report] },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-openapi-validation-hook"])).resolves.toBeGreaterThan(0);
});
