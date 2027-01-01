// vitest: shared-module-graph
import { ROUTE_DECLARES_ACCESS_DOCUMENTATION } from "../../src/docs/route-declares-access.js";
import rule from "../../src/rules/route-declares-access.js";
import { ruleTester } from "./_tester.js";

const tests = ruleTester();
const prefix = "import { Hono as Router } from 'hono'; import { requireAdmin as auth } from './access.js'; const api = new Router(); ";
const openapi = "import { createRoute, OpenAPIHono } from '@hono/zod-openapi'; import { requireAdmin } from './access.js'; ";
const gate = (body: string): string => `${prefix}const staffOnly = async (c, next) => { ${body} }; api.use('/admin/*', staffOnly); api.get('/admin/users', readUsers);`;

tests.run("route-declares-access", rule, {
  valid: [
    ROUTE_DECLARES_ACCESS_DOCUMENTATION.examples[1].files[0].source,
    ROUTE_DECLARES_ACCESS_DOCUMENTATION.examples[3].files[0].source,
    prefix + "api.use('/admin/*', auth); api.get('/admin/users', readUsers);",
    prefix + "api.use('/*', async (c, next) => { if (!isTrusted(c.req.raw)) return c.text('Not found', 404); return next(); }); api.get('/health', health);",
    prefix + "api.use('/admin/*', (c, next) => isTrusted(c.req.raw) ? next() : new Response(null, { status: 403 })); api.get('/admin/users', readUsers);",
    prefix + "api.use(auth); api.get('/admin', readAdmin);",
    gate("if (!c.get('user')) { if (isApi(c)) return c.json({}, 401); return c.redirect('/login'); } await next(); return c.res;"),
    gate("if (!c.get('user')) return c.redirect('/login'); if (!isStaff(c)) return c.html(page, 403); return next();"),
    gate("if (!isStaff(c)) return new Response(null, { status: 403 }); return next();"),
    prefix + "async function staffOnly(c, next) { if (!isStaff(c)) return c.text('Staff only', 403); return next(); } api.get('/admin', staffOnly, readAdmin);",
    prefix + "api.post('/admin', auth(env), save);",
    prefix + "const adminAuth = auth(env); api.use('/admin/*', adminAuth); api.get('/admin/users', readUsers);",
    prefix + "api.get('/assets/*', proxy); api.all('/legacy', dispatch); api.options('/items', preflight);",
    prefix + "const other = fixtureRouter(); other.post('/admin', save);",
    "import { Hono } from './router.js'; const api = new Hono(); api.post('/admin', save);",
    openapi + "const api = new OpenAPIHono(); const r = createRoute({ method: 'post', path: '/items', middleware: requireAdmin(env) }); api.openapi(r, save);",
    openapi + "const api = new OpenAPIHono(); const staffOnly = (c, next) => isStaff(c) ? next() : c.text('Forbidden', 403); const r = createRoute({ method: 'get', path: '/items', middleware: [staffOnly] as const }); api.openapi(r, read);",
    openapi + "const RunRoute = createRoute({ method: 'post', path: '/run' }); class Service { readonly routes: OpenAPIHono; constructor(env: Env) { this.routes = new OpenAPIHono(); const admin = requireAdmin(env); this.routes.use(RunRoute.path, admin); this.routes.openapi(RunRoute, run); } }",
    openapi + "const RouteA = createRoute({ method: 'post', path: '/admin/a' }); const RouteB = createRoute({ method: 'get', path: '/admin/b' }); class Service { readonly routes = new OpenAPIHono(); constructor(env: Env) { const admin = requireAdmin(env); for (const path of ['/admin/a', '/admin/b']) { this.routes.use(path, admin); } this.routes.openapi(RouteA, runA); this.routes.openapi(RouteB, runB); } }",
    openapi + "const RouteA = createRoute({ method: 'post', path: '/admin/a' }); class Service { readonly routes = new OpenAPIHono(); constructor(env: Env) { const admin = requireAdmin(env); for (const route of [RouteA]) { this.routes.use(route.path, admin); } this.routes.openapi(RouteA, runA); } }",
    openapi + "function adminBase() { return { middleware: [requireAdmin(env)] as const }; } const r = createRoute({ ...adminBase(), method: 'post', path: '/admin/a' }); const api = new OpenAPIHono(); api.openapi(r, runA);",
    openapi + "import { sharedBase } from './base.js'; const r = createRoute({ ...sharedBase, method: 'post', path: '/admin/a' }); const api = new OpenAPIHono(); api.openapi(r, runA);",
    openapi + "import { ImportedRoute } from './routes.js'; const api = new OpenAPIHono(); api.openapi(ImportedRoute, runA);",
    openapi + "const r = createRoute({ method: 'options', path: '/items' }); const api = new OpenAPIHono(); api.openapi(r, preflight);",
    openapi + "const r = createRoute({ method: 'get', path: '/assets/*' }); const api = new OpenAPIHono(); api.openapi(r, proxy);",
    "import { OpenAPIHono } from '@hono/zod-openapi'; import { createRoute } from './fake.js'; const api = new OpenAPIHono(); const r = createRoute({ method: 'post', path: '/items' }); api.openapi(r, save);",
    "import { createRoute as def, OpenAPIHono as Api } from '@hono/zod-openapi'; import { requireAdmin } from './access.js'; const api = new Api(); api.use('/admin/*', requireAdmin); api.openapi(def({ method: 'get', path: '/admin/report' }), read);",
    { code: prefix + "api.get('/fixture', fixture);", filename: "/repo/src/http.test.ts" },
    {
      code: "import { Hono } from 'hono'; import { authenticated as allow } from './access.js'; const api = new Hono(); api.get('/items', allow, read);",
      options: [{ markers: ["authenticated"] }],
    },
  ],
  invalid: [
    ROUTE_DECLARES_ACCESS_DOCUMENTATION.examples[0].files[0].source,
    ROUTE_DECLARES_ACCESS_DOCUMENTATION.examples[2].files[0].source,
    prefix + "api.use('/admin/*', auth); api.get('/health', health);",
    prefix + "api.use('/admin/*', (c, next) => { if (!isTrusted(c.req.raw)) return c.text('Not found', 404); return next(); }); api.get('/health', health);",
    prefix + "api.use('/*', async (c, next) => { await next(); return c.text('Handled'); }); api.get('/health', health);",
    prefix + "api.use('/*', async (c, next) => { if (c.req.path) await next(); else await next(); return c.text('Handled'); }); api.get('/health', health);",
    prefix + "api.get('/admin', readAdmin); api.use('*', auth);",
    prefix + "api.get('/admin', logRequest, readAdmin);",
    gate("if (overLimit(c)) return c.text('Slow down', 429); return next();"),
    gate("if (!c.get('user')) return c.redirect('/login'); return next();"),
    gate("await next(); return c.text('Staff only', 403);"),
    gate("c = other; if (!isStaff(c)) return c.text('Staff only', 403); return next();"),
    gate("if (!isStaff(c)) return lookup.text('Staff only', 403); return next();"),
    prefix + "let staffOnly = (c, next) => isStaff(c) ? next() : c.text('Staff only', 403); staffOnly = allowAll; api.get('/admin', staffOnly, readAdmin);",
    prefix + "const staffOnly = (c, next) => isStaff(c) ? next() : c.text('Staff only', 403); api.get('/admin', staffOnly);",
    prefix + "api.use(prefix, auth); api.get('/health', health);",
    prefix + "if (enabled) api.use('*', auth); api.get('/admin', readAdmin);",
    prefix + "function register(auth) { api.get('/admin', auth, readAdmin); }",
    openapi + "const api = new OpenAPIHono(); api.openapi(createRoute({ method: 'post', path: '/items' }), save);",
    openapi + "const api = new OpenAPIHono(); const r = createRoute({ method: 'post', path: '/items', middleware: [logRequest] as const }); api.openapi(r, save);",
    openapi + "const RunRoute = createRoute({ method: 'post', path: '/run' }); class Service { readonly routes: OpenAPIHono; constructor() { this.routes = new OpenAPIHono(); this.routes.openapi(RunRoute, run); } }",
    openapi + "const RunRoute = createRoute({ method: 'post', path: '/run' }); class Service { readonly routes = new OpenAPIHono(); constructor(env: Env) { this.routes.openapi(RunRoute, run); this.routes.use('*', requireAdmin(env)); } }",
    openapi + "const RunRoute = createRoute({ method: 'post', path: '/run' }); const OtherRoute = createRoute({ method: 'post', path: '/other' }); class Service { readonly routes = new OpenAPIHono(); constructor(env: Env) { this.routes.use(OtherRoute.path, requireAdmin(env)); this.routes.openapi(RunRoute, run); } }",
    openapi + "const RouteA = createRoute({ method: 'post', path: '/admin/a' }); const RouteB = createRoute({ method: 'post', path: '/admin/b' }); class Service { readonly routes = new OpenAPIHono(); constructor(env: Env) { for (const path of ['/admin/a']) { this.routes.use(path, requireAdmin(env)); } this.routes.openapi(RouteB, runB); } }",
    openapi + "const RouteA = createRoute({ method: 'post', path: '/admin/a' }); class Service { readonly routes = new OpenAPIHono(); constructor(env: Env) { for (let path of ['/admin/a']) { path = '/other'; this.routes.use(path, requireAdmin(env)); } this.routes.openapi(RouteA, runA); } }",
    openapi + "const RouteA = createRoute({ method: 'post', path: '/admin/a' }); class Service { readonly routes = new OpenAPIHono(); constructor(env: Env) { for (const path of ['/admin/a']) { if (skip) continue; this.routes.use(path, requireAdmin(env)); } this.routes.openapi(RouteA, runA); } }",
    openapi + "const RouteA = createRoute({ method: 'post', path: '/admin/a' }); class Service { readonly routes = new OpenAPIHono(); constructor(env: Env) { let admin = requireAdmin(env); admin = noop; this.routes.use('*', admin); this.routes.openapi(RouteA, runA); } }",
    openapi + "function routeBase() { return { tags: ['admin'] }; } const RouteA = createRoute({ ...routeBase(), method: 'post', path: '/admin/a' }); const api = new OpenAPIHono(); api.openapi(RouteA, runA);",
    openapi + "const RouteA = createRoute({ method: 'post', path: '/admin/a' }); class Service { readonly routes = new OpenAPIHono(); setup(env: Env) { this.routes.use('*', requireAdmin(env)); } register() { this.routes.openapi(RouteA, runA); } }",
  ].map(code => ({ code, errors: [{ messageId: "missingAccess" }] })),
});
