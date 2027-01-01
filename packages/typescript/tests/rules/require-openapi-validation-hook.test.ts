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
const HOOK_IN_TEST = packageWith("test-only", "app.test.ts", "new OpenAPIHono({ defaultHook });");

ruleTester().run("require-openapi-validation-hook", rule, withDefaults({ filename: PLAIN }, {
  valid: [
    { name: "a hook for this route", code: `${APP}app.openapi(route, ${READ}, invalidQuery);` },
    { name: "a default hook", code: `${IMPORT}const app = new OpenAPIHono({ defaultHook: invalidRequest });\napp.openapi(route, ${READ});` },
    { name: "a default hook set later", code: `${APP}app.defaultHook = invalidRequest;\napp.openapi(route, ${READ});` },
    { name: "options from elsewhere", code: `${IMPORT}const app = new OpenAPIHono(options);\napp.openapi(route, ${READ});` },
    { name: "options with a spread", code: `${IMPORT}const app = new OpenAPIHono({ ...options, strict: false });\napp.openapi(route, ${READ});` },
    { name: "a parent router in the package has the hook", filename: HOOKED_PARENT, code: `${APP}app.openapi(route, ${READ});` },
    { name: "a router from a factory", code: `${IMPORT}const app = createRouter();\napp.openapi(route, ${READ});` },
    { name: "a handler that reads no validated data", code: `${APP}app.openapi(route, (c) => c.json({}, 200));` },
    { name: "a plain path parameter cannot fail", code: `${APP}app.openapi(route, (c) => c.json(find(c.req.valid("param").id), 200));` },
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
    { name: "a typed parameter", code: `import { type OpenAPIHono } from "@hono/zod-openapi";\nfunction register(routes: OpenAPIHono<Env>) { routes.openapi(route, ${READ}); }`, errors: [report] },
    { name: "every route of a chain", code: `${IMPORT}export const app = new OpenAPIHono().openapi(first, ${READ}).openapi(second, ${READ});`, errors: [report, report] },
    { name: "a router with a base path", code: `${IMPORT}const app = new OpenAPIHono().basePath("/v1");\napp.openapi(route, ${READ});`, errors: [report] },
    { name: "a base path of another router", code: `${APP}const v1 = app.basePath("/v1");\nv1.openapi(route, ${READ});`, errors: [report] },
    { name: "an envelope with a text error", code: `${APP}const Invalid = z.object({ success: z.literal(false), error: z.string() });\napp.openapi(route, ${READ});`, errors: [report] },
    { name: "only the route without a hook", code: `${APP}app.openapi(first, ${READ}, invalidQuery);\napp.openapi(second, ${READ});`, errors: [{ ...report, line: 4 }] },
    { name: "a hook that only a test sets", filename: HOOK_IN_TEST, code: `${APP}app.openapi(route, ${READ});`, errors: [report] },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-openapi-validation-hook"])).resolves.toBeGreaterThan(0);
});
