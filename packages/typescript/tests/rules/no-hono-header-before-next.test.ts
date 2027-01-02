import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-hono-header-before-next.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const HEAD = 'import { Hono, type Context, type MiddlewareHandler } from "hono";\nconst app = new Hono();\n';
const use = (body: string): string => `${HEAD}app.use("*", async (c, next) => { ${body} });`;
const SET = 'c.header("cache-control", "no-store");';
const errors = [{ messageId: "headerBeforeNext" as const }];

ruleTester().run("no-hono-header-before-next", rule, withDefaults({ filename: "src/app.ts" }, {
  valid: [
    { name: "a header after next", code: use(`await next(); ${SET}`) },
    { name: "a header after next unless the handler chose one", code: use(`await next(); if (!c.res.headers.has("cache-control")) ${SET}`) },
    { name: "a refusal that does not call next", code: use(`if (!c.req.header("x-key")) { c.header("www-authenticate", "Basic"); return c.text("Unauthorized", 401); } await next();`) },
    { name: "a refusal in both branches", code: use(`if (a) { ${SET} if (b) { return c.text("b"); } else { return c.text("c"); } } await next();`) },
    { name: "a handler that answers", code: `${HEAD}app.get("/", (c) => { ${SET} return c.json({}); });` },
    { name: "a handler with an unused next", code: `${HEAD}app.get("/", (c, next) => { ${SET} return c.json({}); });` },
    { name: "an answer in a switch case", code: use(`switch (c.req.method) { case "OPTIONS": ${SET} return c.body(null, 204); } await next();`) },
    { name: "an answer in a try", code: use(`if (a) { ${SET} try { return c.text("no"); } finally { done(); } } await next();`) },
    { name: "a header set in the returned expression", code: use(`if (a) return (${SET.slice(0, -1)}, c.text("no")); await next();`) },
    { name: "a response that was read before", code: use(`c.res.headers.set("vary", "Origin"); ${SET} await next();`) },
    { name: "a header on the response itself", code: use(`c.res.headers.set("cache-control", "no-store"); await next();`) },
    { name: "a header set again after next", code: use(`${SET} await next(); c.res.headers.set("Cache-Control", "no-store");`) },
    { name: "the type of the body", code: use(`c.header("Content-Type", "text/plain"); await next();`) },
    { name: "a request header", code: use(`const key = c.req.header("x-key"); await next();`) },
    { name: "a list of headers set again after next", code: use(`for (const [name, value] of HEADERS) c.header(name, value); await next(); for (const [name, value] of HEADERS) c.header(name, value);`) },
    { name: "a next in another function", code: use(`${SET} later(() => next()); return c.text("x");`) },
    { name: "a router of another package", code: `import { Router } from "other";\nimport { z } from "@hono/zod-openapi";\nconst app = new Router();\napp.use(async (c, next) => { ${SET} await next(); });` },
    { name: "a middleware type of another package", code: `import type { MiddlewareHandler } from "astro";\nimport { Hono } from "hono";\nexport const guard: MiddlewareHandler = async (c, next) => { ${SET} await next(); };` },
    { name: "a test file", filename: "src/app.test.ts", code: use(`${SET} await next();`) },
  ],
  invalid: [
    { name: "a header before next", code: use(`${SET} await next();`), errors },
    { name: "a returned next", code: use(`${SET} return next();`), errors },
    { name: "one report for several headers", code: use(`${SET} c.header("pragma", "no-cache"); await next();`), errors },
    { name: "a refusal between the header and next", code: use(`${SET} if (!c.get("user")) return c.text("Unauthorized", 401); await next();`), errors },
    { name: "a header in a branch", code: use(`if (c.req.path.startsWith("/admin")) { ${SET} } await next();`), errors },
    { name: "a next in a try", code: use(`${SET} try { await next(); } finally { done(); }`), errors },
    { name: "a header in a loop that stops", code: use(`for (const allowed of ALLOWED) { if (origin === allowed) { c.header("access-control-allow-origin", allowed); break; } } await next();`), errors },
    { name: "a header in a switch case that stops", code: use(`switch (kind) { case "a": ${SET} break; default: return c.text("x"); } await next();`), errors },
    { name: "a next in the same switch case", code: use(`switch (kind) { case "a": ${SET} await next(); }`), errors },
    { name: "a log that names the header after next", code: use(`c.header("x-request-id", id); await next(); console.log({ "x-request-id": id, status: c.res.status });`), errors },
    { name: "a longer header name after next", code: use(`c.header("x-a", "1"); await next(); c.header("x-a-b", "1");`), errors },
    { name: "a header name in a variable", code: use(`c.header(name, "1"); await next(); console.log(c.res.status);`), errors },
    { name: "a list of headers", code: use(`for (const [name, value] of HEADERS) { c.header(name, value); } await next();`), errors },
    { name: "another header after next", code: use(`${SET} await next(); c.header("x-request-id", "1");`), errors },
    { name: "a typed function", code: `${HEAD}function noStore(c: Context, next: () => Promise<void>) { ${SET} return next(); }\napp.use(noStore);`, errors },
    { name: "middleware made with createMiddleware", code: `import { createMiddleware } from "hono/factory";\nexport const noStore = createMiddleware(async (c, next) => { ${SET} await next(); });`, errors },
    { name: "middleware made with defineMiddleware", code: `import { defineMiddleware as define } from "hono/handler";\nexport const noStore = define<Env>(async (c, next) => { ${SET} await next(); });`, errors },
    { name: "a variable typed as middleware", code: `${HEAD}export const noStore: MiddlewareHandler<Env> = async (c, next) => { ${SET} await next(); };`, errors },
    { name: "a variable typed with a local alias", code: `${HEAD}type Guard = MiddlewareHandler<Env>;\nexport const noStore: Guard = async (c, next) => { ${SET} await next(); };`, errors },
    { name: "middleware returned by a typed function", code: `${HEAD}export function noStore(): MiddlewareHandler { if (off) { return async (c, next) => { ${SET} await next(); }; } return pass; }`, errors },
    { name: "middleware returned by a typed arrow function", code: `${HEAD}export const noStore = (): MiddlewareHandler => async (c, next) => { ${SET} await next(); };`, errors },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-hono-header-before-next"])).resolves.toBeGreaterThan(0);
});
