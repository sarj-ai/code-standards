import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-shared-request-and-server-error-status.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const hono = (body: string): string => `import { Hono } from "hono";\nconst app = new Hono();\napp.post("/orders", async (c) => { ${body} });`;
const fetch = (body: string): string => `export async function POST(request: Request): Promise<Response> { ${body} }`;
const route = (body: string): string => `import { Hono } from "hono";\nconst app = new Hono();\napp.get("/orders/:id", async (c) => { ${body} });`;
const LOAD = "return c.json(await loadOrder(c.env.DB, c.req.param('id')));";
const SAVE = "await saveOrder(c.env.DB, body);";
const answer = (status: number | string): string => `return c.json({ error: "Failed" }, ${status});`;
const respond = (status: number): string => `return Response.json({ error: "Failed" }, { status: ${status} });`;
const bodyAsServerError = [{ messageId: "bodyAsServerError" as const }];
const serverErrorAsRequestError = [{ messageId: "serverErrorAsRequestError" as const }];

ruleTester().run("no-shared-request-and-server-error-status", rule, withDefaults({ filename: "src/orders.ts" }, {
  valid: [
    { name: "a read outside the try", code: hono(`const body = await c.req.json().catch(() => null); try { ${SAVE} return c.json({}); } catch { ${answer(500)} }`) },
    { name: "a read with its own catch method", code: hono(`try { const body = await c.req.json().catch(() => null); ${SAVE} return c.json({}); } catch { ${answer(500)} }`) },
    { name: "a read with a second then argument", code: hono(`try { const body = await c.req.json().then(keep, drop); ${SAVE} return c.json({}); } catch { ${answer(500)} }`) },
    { name: "a read in its own try", code: hono(`try { let body; try { body = await c.req.json(); } catch { ${answer(400)} } ${SAVE} return c.json({}); } catch { ${answer(500)} }`) },
    { name: "a read alone answered with 400", code: hono(`let body; try { body = await c.req.json(); } catch { ${answer(400)} } ${SAVE} return c.json({});`) },
    { name: "a read and its validation answered with 400", code: hono(`try { const body = await Order.parseAsync(await c.req.json()); return c.json(body); } catch { ${answer(400)} }`) },
    { name: "a helper that decodes the form", code: fetch(`let file; try { file = await fileFromForm(await request.formData(), MAX_BYTES); } catch { ${respond(400)} } return Response.json(await store(file));`) },
    { name: "a limit on the body by a helper", code: fetch(`try { const body = await request.json(); await assertShape(body.items, Shape); return Response.json({}); } catch { ${respond(400)} }`) },
    { name: "path parameters of Next", code: `import { cookies } from "next/headers";\n${fetch(`try { const jar = await cookies(); const { id } = await params; const body = await request.json(); return Response.json({ id, body, jar }); } catch { ${respond(400)} }`)}` },
    { name: "work that handles its own failure", code: hono(`try { const body = await c.req.json(); await track(c.env.Q).catch(() => undefined); await track(c.env.Q).then(keep, drop); await Promise.allSettled([track(c.env.Q)]); return c.json(body); } catch { ${answer(400)} }`) },
    { name: "a local helper that handles its own failure", code: `async function track(db) { try { await db.ping(); } catch {} }\n${hono(`try { const body = await c.req.json(); await track(c.env.DB); return c.json(body); } catch { ${answer(400)} }`)}` },
    { name: "work that may be a validator", code: fetch(`try { const body = await request.json(); await assertOrder(body); await readAll(); return Response.json({}); } catch { ${respond(400)} }`) },
    { name: "a secret from a local env", code: hono(`const env = c.env; const { JWT_SECRET: secret } = c.env; try { const body = await c.req.json(); await check(body, env.JWT_SECRET); await check(body, secret); return c.json({}); } catch { ${answer(400)} }`) },
    { name: "a record loaded before the try", code: hono(`const user = (await getUser(c.env.DB)) as User; const { plan } = await getPlan(c.env.DB); try { const body = await c.req.json(); await check(user, body); await check(plan, body); return c.json({}); } catch { ${answer(400)} }`) },
    { name: "wrapped work that handles its own failure", code: hono(`try { const body = await c.req.json(); await Promise.all([track(c.env.Q).catch(drop), check(body)]); await track(c.env.Q).catch(drop).finally(done); await c.env.Q.send(body).catch(drop).finally(done); const [error] = await to(save(c.env.DB, body)); if (error) return c.json({}, 500); return c.json({}); } catch { ${answer(400)} }`) },
    { name: "a value computed from a binding", code: hono(`const isProd = c.env.ENVIRONMENT === "production"; const config = readConfig(c.env); try { const body = await c.req.json(); await Order.parseAsync({ ...body, isProd }); await check(body, config.maxItems); await check(body, config); return c.json({}); } catch { ${answer(400)} }`) },
    { name: "a helper that gets one object", code: fetch(`try { return Response.json(await request.json()); } catch { return jsonResponse({ ok: false, status: 500 }); }`) },
    { name: "a read given to a wrapper", code: hono(`try { const [error, body] = await to(c.req.json()); if (error) { ${answer(400)} } ${SAVE} return c.json({}); } catch { ${answer(500)} }`) },
    { name: "a settled read", code: fetch(`try { const [body] = await Promise.allSettled([request.json()]); return Response.json(body); } catch { ${respond(500)} }`) },
    { name: "a token checked with a key", code: `import { verify } from "hono/jwt";\n${hono(`try { const { token } = await c.req.json(); await verify(token, c.env.JWT, "HS256"); await check(token, c.env.JWT_SECRET); return c.json({}); } catch { ${answer(401)} }`)}` },
    { name: "route parameters that are validated", code: `export async function POST(request: Request, context: Context) { try { const { id } = await context.params; await Id.parseAsync(id); return Response.json(await request.json()); } catch { ${respond(400)} } }` },
    { name: "a status in the body only", code: fetch(`try { return Response.json(await request.json()); } catch { return Response.json({ ok: false, status: 500 }); }`) },
    { name: "a success status beside one in the body", code: hono(`try { return c.json(await c.req.json()); } catch { return c.json({ status: 500 }, 200); }`) },
    { name: "a number that is not a status", code: hono(`try { return c.json(await c.req.json()); } catch { return retryLater("busy", 500); }`) },
    { name: "a status chosen by the error", code: hono(`try { const body = await c.req.json(); ${SAVE} return c.json({}); } catch (error) { if (error instanceof SyntaxError) ${answer(400)} ${answer(500)} }`) },
    { name: "a conditional status", code: hono(`try { const body = await c.req.json(); ${SAVE} return c.json({}); } catch (error) { ${answer("error instanceof SyntaxError ? 400 : 500")} }`) },
    { name: "a helper that chooses the status", code: hono(`try { const body = await c.req.json(); ${SAVE} return c.json({}); } catch (error) { return failure(c, error); }`) },
    { name: "a rethrow", code: hono(`try { const body = await c.req.json(); ${SAVE} return c.json({}); } catch (error) { if (isOutage(error)) throw error; ${answer(400)} }`) },
    { name: "a catch that goes on", code: hono(`try { const body = await c.req.json(); ${SAVE} } catch { if (strict) { ${answer(500)} } } return c.json({});`) },
    { name: "a success answer", code: hono(`try { const body = await c.req.json(); ${SAVE} return c.json({}); } catch { return c.json({ ok: false }, 200); }`) },
    { name: "a provider's response", code: `export async function load(): Promise<Response> { try { const response = await fetch(URL); return Response.json(await response.json()); } catch { ${respond(502)} } }` },
    { name: "a context of another library", code: `import { Hono } from "hono";\nexport async function save(c: OtherContext) { try { const body = await c.req.json(); ${SAVE} } catch { ${answer(500)} } }` },
    { name: "a read in another function", code: hono(`try { register(async () => c.req.json()); return c.json({}); } catch { ${answer(500)} }`) },
    { name: "a try without a catch", code: hono(`try { const body = await c.req.json(); ${SAVE} } finally { done(); } return c.json({});`) },
    { name: "no body and a server failure answered with 500", code: route(`try { ${LOAD} } catch { ${answer(500)} }`) },
    { name: "no body and a missing record separated from a failure", code: route(`try { ${LOAD} } catch (error) { const status = error instanceof MissingOrder ? 404 : 500; ${answer("status")} }`) },
    { name: "no body and a status taken from the error", code: route(`try { ${LOAD} } catch (error) { ${answer("error.status")} }`) },
    { name: "no body and one unknown status", code: route(`try { ${LOAD} } catch (error) { ${answer("error instanceof MissingOrder ? 404 : error.status")} }`) },
    { name: "no body and a session that can't be checked", code: route(`try { ${LOAD} } catch { ${answer(401)} }`) },
    { name: "no body and a conflict", code: route(`try { ${LOAD} } catch { ${answer(409)} }`) },
    { name: "no body and only a validation", code: route(`try { return c.json(await Id.parseAsync(c.req.param("id"))); } catch { ${answer(400)} }`) },
    { name: "no body and a secret", code: route(`try { return c.json(await decode(c.req.param("id"), c.env.LINK_SECRET)); } catch { ${answer(400)} }`) },
    { name: "no body and work that handles its own failure", code: `async function loadOrder(db) { try { return await db.ping(); } catch { return null; } }\n${route(`try { ${LOAD} } catch { ${answer(400)} }`)}` },
    { name: "no body and a validator with all bindings", code: route(`try { return c.json(await verifyLink(c.req.param("id"), c.env)); } catch { ${answer(400)} }`) },
    { name: "no body and a helper that gets the request", code: route(`try { await readEvent(c.req.raw, c.env); await readEvent(c.req, c.env); await readEvent(c, c.env.DB); return c.json({}); } catch { ${answer(400)} }`) },
    { name: "no body and a Fetch request given to a helper", code: `export async function load(request: Request, env: Env): Promise<Response> { try { return Response.json(await readEvent(request, env)); } catch { ${respond(400)} } }` },
    { name: "no body and an audience or a pepper", code: route(`const audience = c.env.POLICY_AUD; try { await open(c.req.param("id"), audience); await open(c.req.param("id"), c.env.LINK_SIGNING_PEPPER); return c.json({}); } catch { ${answer(400)} }`) },
    { name: "constants that name each other", code: route(`const first = make(second); const second = make(first); const own = make(own); try { await first.run(); await own.run(); return c.json({}); } catch { ${answer(400)} }`) },
    { name: "no body and the env of another object", code: `export async function load(job: Job) { try { return Response.json(await read(job.env.DB)); } catch { ${respond(400)} } }` },
    { name: "a test file", filename: "src/orders.test.ts", code: hono(`try { const body = await c.req.json(); ${SAVE} } catch { ${answer(500)} }`) },
  ],
  invalid: [
    {
      name: "a broken body answered with 500",
      code: hono(`try { const body = await c.req.json(); ${SAVE} return c.json({}); } catch { ${answer(500)} }`),
      errors: [{ messageId: "bodyAsServerError", data: { read: "c.req.json()", status: "500" } }],
    },
    { name: "only the body read answered with 500", code: hono(`try { return c.json(parse(await c.req.json())); } catch { ${answer(500)} }`), errors: bodyAsServerError },
    { name: "a logged error", code: hono(`try { const body = await c.req.parseBody(); ${SAVE} return c.json({}); } catch (error) { console.error(error); const message = error instanceof Error ? error.message : "Failed"; return c.json({ error: message }, 500); }`), errors: bodyAsServerError },
    { name: "a typed read", code: hono(`try { const body = (await c.req.json<{ id: string }>()) as Order; ${SAVE} return c.json({}); } catch { ${answer(500)} }`), errors: bodyAsServerError },
    { name: "the same status on two paths", code: hono(`try { const body = await c.req.json(); ${SAVE} return c.json({}); } catch (error) { if (error instanceof Error) { ${answer(500)} } return c.text("Failed", 500); }`), errors: bodyAsServerError },
    { name: "a Fetch request", code: fetch(`try { const body = await request.json(); return Response.json(await save(body)); } catch { ${respond(500)} }`), errors: bodyAsServerError },
    { name: "a NextRequest and NextResponse", code: `import { NextRequest, NextResponse } from "next/server";\nexport async function POST(req: NextRequest) { try { const form = await req.formData(); return NextResponse.json(await save(form)); } catch { return NextResponse.json({}, { status: 502 }); } }`, errors: bodyAsServerError },
    { name: "a read among other promises", code: fetch(`try { const [body, { id }] = await Promise.all([request.json(), params]); return Response.json(await save(id, body)); } catch { ${respond(500)} }`), errors: bodyAsServerError },
    { name: "a response helper", code: fetch(`try { const body = await request.json(); return Response.json(await save(body)); } catch { return jsonError("Failed", 500); }`), errors: bodyAsServerError },
    { name: "a new Response", code: fetch(`try { const body = await request.json(); return Response.json(await save(body)); } catch { return new Response("Failed", { status: 500 }); }`), errors: bodyAsServerError },
    { name: "the same status in the body", code: fetch(`try { return Response.json(await request.json()); } catch { return Response.json({ status: 500 }, { status: 500 }); }`), errors: bodyAsServerError },
    { name: "a read over two lines", code: hono(`try { return c.json(await c.req\n.json()); } catch { ${answer(500)} }`), errors: [{ messageId: "bodyAsServerError", data: { read: "c.req.json()", status: "500" } }] },
    { name: "a named status", code: `const FAILED = 500;\n${hono(`try { const body = await c.req.json(); ${SAVE} return c.json({}); } catch { ${answer("FAILED")} }`)}`, errors: bodyAsServerError },
    {
      name: "a database failure answered with 400",
      code: hono(`try { const body = await c.req.json(); ${SAVE} return c.json({}); } catch { ${answer(400)} }`),
      errors: [{ messageId: "serverErrorAsRequestError", data: { work: "saveOrder()", status: "400" } }],
    },
    { name: "bindings taken apart", code: hono(`try { const { DB } = c.env; const body = await c.req.json(); await loadOrders(DB); return c.json(body); } catch { ${answer(400)} }`), errors: serverErrorAsRequestError },
    { name: "a client made from the bindings", code: hono(`const db = drizzle(c.env.DB); try { const body = await c.req.json(); await db.insert(orders).values(body); return c.json({}); } catch { ${answer(400)} }`), errors: serverErrorAsRequestError },
    { name: "a local env and a renamed binding", code: hono(`const env = c.env; const { ADMIN_DB: db } = c.env; try { const body = await c.req.json(); await check(body); await save(env.TOKENS_KV, body); await save(db, body); return c.json({}); } catch { ${answer(400)} }`), errors: [{ messageId: "serverErrorAsRequestError", data: { work: "save()", status: "400" } }] },
    { name: "a renamed binding", code: hono(`const { ADMIN_DB: db } = c.env; try { const body = await c.req.json(); await save(db, body); return c.json({}); } catch { ${answer(400)} }`), errors: serverErrorAsRequestError },
    { name: "the env of a Worker", code: `export async function save(request: Request, env: Env): Promise<Response> { try { const body = await request.json(); await env.DB.prepare(SQL).bind(body.id).run(); return Response.json({}); } catch { ${respond(400)} } }`, errors: serverErrorAsRequestError },
    { name: "a typed context", code: `import type { Context } from "hono";\nexport async function save(c: Context): Promise<Response> { try { const body = Order.parse(await c.req.json()); ${SAVE} return c.json({}); } catch { ${answer(400)} } }`, errors: serverErrorAsRequestError },
    {
      name: "no body and a database failure answered with 400",
      code: route(`try { ${LOAD} } catch { ${answer(400)} }`),
      errors: [{ messageId: "serverErrorAsRequestError", data: { work: "loadOrder()", status: "400" } }],
    },
    {
      name: "no body and a status chosen by the text of the error",
      code: route(`try { ${LOAD} } catch (error) { const message = String(error); const status = message === "Order not found" ? 404 : 400; return c.json({ error: message }, status); }`),
      errors: [{ messageId: "serverErrorAsRequestError", data: { work: "loadOrder()", status: "404 or 400" } }],
    },
    { name: "no body and two client statuses", code: route(`try { ${LOAD} } catch (error) { if (error instanceof Duplicate) ${answer(409)} ${answer(422)} }`), errors: [{ messageId: "serverErrorAsRequestError", data: { work: "loadOrder()", status: "409 or 422" } }] },
    { name: "the first of two equal answers", code: route(`try { ${LOAD} } catch (error) {\nif (error instanceof Missing) ${answer(404)}\nif (isLate(error)) ${answer(400)}\n${answer(400)} }`), errors: [{ messageId: "serverErrorAsRequestError", data: { work: "loadOrder()", status: "404 or 400" }, line: 5 }] },
    { name: "a body read before the try", code: hono(`const body = await c.req.json().catch(() => null); try { ${SAVE} return c.json({}); } catch { ${answer(400)} }`), errors: serverErrorAsRequestError },
    { name: "a body and a status chosen by the text of the error", code: hono(`try { const body = await c.req.json(); ${SAVE} return c.json({}); } catch (error) { ${answer('error.message === "Order not found" ? 404 : 400')} }`), errors: serverErrorAsRequestError },
    { name: "a broken body answered with one of two server errors", code: hono(`try { const body = await c.req.json(); ${SAVE} return c.json({}); } catch (error) { ${answer("isTimeout(error) ? 504 : 500")} }`), errors: [{ messageId: "bodyAsServerError", data: { read: "c.req.json()", status: "504 or 500" } }] },
    { name: "the env of a Worker class", code: `export class Orders extends WorkerEntrypoint<Env> { async fetch(request: Request): Promise<Response> { try { return Response.json(await loadOrder(this.env.DB, request.url)); } catch { ${respond(400)} } } }`, errors: serverErrorAsRequestError },
    { name: "a query without a body", code: "export async function GET(): Promise<Response> { try { return Response.json(await sql`SELECT 1`); } catch { return Response.json({}, { status: 404 }); } }", errors: serverErrorAsRequestError },
    {
      name: "a query",
      code: fetch("try { const body = await request.json(); const rows = await sql`SELECT 1`; return Response.json({ rows, body }); } catch { return Response.json({}, { status: 400 }); }"),
      errors: [{ messageId: "serverErrorAsRequestError", data: { work: "other awaited calls", status: "400" } }],
    },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-shared-request-and-server-error-status"])).resolves.toBeGreaterThan(0);
});
