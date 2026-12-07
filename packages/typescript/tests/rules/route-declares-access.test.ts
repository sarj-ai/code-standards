// vitest: shared-module-graph
import { ROUTE_DECLARES_ACCESS_DOCUMENTATION } from "../../src/docs/route-declares-access.js";
import rule from "../../src/rules/route-declares-access.js";
import { ruleTester } from "./_tester.js";

const tests = ruleTester();
const prefix = "import { Hono as Router } from 'hono'; import { requireAdmin as auth } from './access.js'; const api = new Router(); ";

tests.run("route-declares-access", rule, {
  valid: [
    ROUTE_DECLARES_ACCESS_DOCUMENTATION.examples[1].files[0].source,
    prefix + "api.use('/admin/*', auth); api.get('/admin/users', readUsers);",
    prefix + "api.use('/*', async (c, next) => { if (!isTrusted(c.req.raw)) return c.text('Not found', 404); return next(); }); api.get('/health', health);",
    prefix + "api.use('/admin/*', (c, next) => isTrusted(c.req.raw) ? next() : new Response(null, { status: 403 })); api.get('/admin/users', readUsers);",
    prefix + "api.use(auth); api.get('/admin', readAdmin);",
    prefix + "api.post('/admin', auth(env), save);",
    prefix + "api.get('/assets/*', proxy); api.all('/legacy', dispatch); api.options('/items', preflight);",
    prefix + "const other = fixtureRouter(); other.post('/admin', save);",
    "import { Hono } from './router.js'; const api = new Hono(); api.post('/admin', save);",
    { code: prefix + "api.get('/fixture', fixture);", filename: "/repo/src/http.test.ts" },
    {
      code: "import { Hono } from 'hono'; import { authenticated as allow } from './access.js'; const api = new Hono(); api.get('/items', allow, read);",
      options: [{ markers: ["authenticated"] }],
    },
  ],
  invalid: [
    ROUTE_DECLARES_ACCESS_DOCUMENTATION.examples[0].files[0].source,
    prefix + "api.use('/admin/*', auth); api.get('/health', health);",
    prefix + "api.use('/admin/*', (c, next) => { if (!isTrusted(c.req.raw)) return c.text('Not found', 404); return next(); }); api.get('/health', health);",
    prefix + "api.use('/*', async (c, next) => { await next(); return c.text('Handled'); }); api.get('/health', health);",
    prefix + "api.use('/*', async (c, next) => { if (c.req.path) await next(); else await next(); return c.text('Handled'); }); api.get('/health', health);",
    prefix + "api.get('/admin', readAdmin); api.use('*', auth);",
    prefix + "api.get('/admin', logRequest, readAdmin);",
    prefix + "api.use(prefix, auth); api.get('/health', health);",
    prefix + "if (enabled) api.use('*', auth); api.get('/admin', readAdmin);",
    prefix + "function register(auth) { api.get('/admin', auth, readAdmin); }",
  ].map(code => ({ code, errors: [{ messageId: "missingAccess" }] })),
});
