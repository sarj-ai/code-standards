import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-success-status-for-invalid-request.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const HEAD = 'import { type NextRequest, NextResponse } from "next/server";\nimport { BodySchema, IdSchema, UserSchema } from "@/lib/schemas";\nconst NO_STORE = { "Cache-Control": "no-store" } as const;\n';
const handler = (body: string): string =>
  `${HEAD}export async function POST(req: NextRequest, { params }: { params: Promise<{ id: string }> }) { ${body} return NextResponse.json({ ok: true }); }`;
const refusing = (answer: string, input = "await req.json()"): string =>
  handler(`const parsed = BodySchema.safeParse(${input}); if (!parsed.success) return ${answer};`);
const honoRoute = (body: string): string =>
  `import { Hono } from "hono";\nimport { BodySchema } from "./schemas.js";\nconst app = new Hono();\napp.post("/", async (c) => { const parsed = BodySchema.safeParse(await c.req.json()); ${body} return c.json({ ok: true }); });`;
const REFUSAL = 'NextResponse.json({ error: "bad_request", ok: false })';
const errors = [{ messageId: "successStatus" as const }];

ruleTester().run("no-success-status-for-invalid-request", rule, withDefaults({ filename: "app/api/orders/route.ts" }, {
  valid: [
    { name: "an error status", code: refusing("NextResponse.json({ ok: false }, { status: 400 })") },
    { name: "an error status in a constant", code: `const BAD = { status: 422 };\n${refusing("NextResponse.json({ ok: false }, BAD)")}` },
    { name: "a status known only at runtime", code: refusing("NextResponse.json({ ok: false }, { status: statusOf(parsed.error) })") },
    { name: "options from elsewhere", code: refusing("NextResponse.json({ ok: false }, options)") },
    { name: "options with a spread", code: refusing("NextResponse.json({ ok: false }, { ...options })") },
    { name: "a fallback answer that reports no failure", code: refusing("NextResponse.json({ items: [] })") },
    { name: "an empty error", code: refusing("NextResponse.json({ error: null, items: [] })") },
    { name: "a body built elsewhere", code: refusing("NextResponse.json(failure(parsed.error))") },
    { name: "a local response helper", code: refusing('json({ error: "bad_request" })') },
    { name: "a broken reply of another service", code: refusing(REFUSAL, 'await (await fetch("https://api.example.com")).json()') },
    { name: "a record loaded for the request", code: refusing(REFUSAL, "await loadUser(parsedId.data)") },
    { name: "a record found with the whole body", code: refusing(REFUSAL, "await findOrder(await req.json())") },
    { name: "a server setting", code: refusing(REFUSAL, "process.env.API_KEY") },
    { name: "a variable that may hold a loaded record", code: handler(`let raw = await req.json(); if (raw === null) raw = await loadDraft(); const parsed = BodySchema.safeParse(raw); if (!parsed.success) return ${REFUSAL};`) },
    { name: "the success branch", code: handler(`const parsed = BodySchema.safeParse(await req.json()); if (parsed.success) return ${REFUSAL};`) },
    { name: "a further condition in the failure branch", code: handler(`const parsed = BodySchema.safeParse(await req.json()); if (!parsed.success) { if (isPreview) return ${REFUSAL}; return NextResponse.json({}, { status: 400 }); }`) },
    { name: "a tool that a voice agent calls", filename: "app/api/tools/[tool]/route.ts", code: refusing(REFUSAL) },
    { name: "a voice action", filename: "app/api/voice/action/route.ts", code: refusing(REFUSAL) },
    { name: "a webhook", filename: "src/webhook.ts", code: refusing(REFUSAL) },
    { name: "a test server", filename: "app/api/orders/route.test.ts", code: refusing(REFUSAL) },
    { name: "a request of an unknown type", code: `${HEAD}async function read(req: Job) { const parsed = BodySchema.safeParse(await req.json()); if (!parsed.success) return ${REFUSAL}; }` },
    { name: "a NextResponse of another module", code: refusing(REFUSAL).replace('"next/server"', '"./server"') },
    { name: "a local Response", code: `class Response { static json(body: unknown) { return body; } }\n${refusing('Response.json({ error: "bad" })')}` },
    { name: "a Hono status argument", code: honoRoute('if (!parsed.success) return c.json({ error: "bad" }, 400);') },
    { name: "a Hono status set before", code: honoRoute('if (!parsed.success) { c.status(400); return c.json({ error: "bad" }); }') },
    { name: "a Hono status set before the check", code: honoRoute('if (!parsed.success) return c.json({ error: "bad" });').replace("const parsed", "c.status(400); const parsed") },
    ...["c.env", 'c.get("user")', 'await c.env.KV.get("settings", "json")', "await loadSettings(c)"].map((input) => ({
      name: `Hono server data: ${input}`,
      code: honoRoute('if (!parsed.success) return c.json({ error: "bad" });').replace("await c.req.json()", input),
    })),
    { name: "the environment of a worker", code: `${HEAD}export default { async fetch(request: Request, env: Env) { const parsed = BodySchema.safeParse(env); if (!parsed.success) return ${REFUSAL}; } };` },
    { name: "a session looked up for the request", code: refusing(REFUSAL, "await getSession(req)") },
    { name: "a forwarded request", code: refusing(REFUSAL, "await (await fetch(req)).json()") },
    { name: "a record loaded in a then", code: refusing(REFUSAL, "await req.json().then(loadOrder)") },
    { name: "a loaded record with a client field", code: handler(`const { id } = await params; const parsed = BodySchema.safeParse({ ...record, id }); if (!parsed.success) return ${REFUSAL};`) },
    { name: "a JSON-RPC error", code: refusing('NextResponse.json({ error: { code: -32600 }, id: null, jsonrpc: "2.0" })') },
    { name: "a success flag beside a warning", code: refusing('NextResponse.json({ error: "ignored", items: [], ok: true })') },
    { name: "an undefined error", code: refusing("NextResponse.json({ error: undefined, items: [] })") },
    { name: "options that get a status later", code: handler(`const parsed = BodySchema.safeParse(await req.json()); const init: ResponseInit = {}; if (!parsed.success) { init.status = 400; return NextResponse.json({ ok: false }, init); }`) },
  ],
  invalid: [
    { name: "no options", code: refusing(REFUSAL), errors },
    { name: "a block", code: handler(`const parsed = BodySchema.safeParse(await req.json()); if (!parsed.success) { log(parsed.error); return ${REFUSAL}; }`), errors },
    { name: "options without a status", code: refusing('NextResponse.json({ error: "bad" }, { headers: NO_STORE })'), errors },
    { name: "an explicit 200", code: refusing("NextResponse.json({ success: false }, { status: 200 })"), errors },
    { name: "a typed body", code: refusing('NextResponse.json({ chips: [], error: "bad" } satisfies ChatReply)'), errors },
    { name: "a body in a constant", code: `const REFUSED = { ok: false } as const;\n${refusing("NextResponse.json(REFUSED)")}`, errors },
    { name: "an error taken from the parser", code: refusing("NextResponse.json({ error: parsed.error.issues })"), errors },
    { name: "the global Response", code: refusing('Response.json({ error: "bad" })'), errors },
    { name: "broken JSON read as null", code: refusing(REFUSAL, "await req.json().catch(() => null)"), errors },
    { name: "a helper that reads the request", code: refusing(REFUSAL, "await readBody(req)"), errors },
    { name: "a decoded body", code: handler(`const decoded = await readBody(req); const parsed = BodySchema.safeParse(decoded.json ? decoded.value : null); if (!parsed.success) return ${REFUSAL};`), errors },
    { name: "a function that decodes the body text", code: refusing(REFUSAL, "recordOrNull(await req.json())"), errors },
    { name: "a body read in a try", code: handler(`let raw: unknown = null; try { raw = await req.json(); } catch { raw = null; } const parsed = BodySchema.safeParse(raw); if (!parsed.success) return ${REFUSAL};`), errors },
    { name: "the query", code: refusing(REFUSAL, "Object.fromEntries(req.nextUrl.searchParams)"), errors },
    { name: "a query value of a URL", code: refusing(REFUSAL, 'new URL(req.url).searchParams.get("id")'), errors },
    { name: "a path parameter", code: handler(`const { id } = await params; const parsed = IdSchema.safeParse(id); if (!parsed.success) return ${REFUSAL};`), errors },
    { name: "a second check of checked data", code: handler(`const form = BodySchema.safeParse(await req.json()); if (!form.success) return NextResponse.json({}, { status: 400 }); const parsed = UserSchema.safeParse({ name: form.data.name }); if (!parsed.success) return ${REFUSAL};`), errors },
    { name: "an empty object for broken JSON", code: handler(`let raw: unknown; try { raw = await req.json(); } catch { raw = {}; } const parsed = BodySchema.safeParse(raw); if (!parsed.success) return ${REFUSAL};`), errors },
    { name: "one of two parts of the body", code: handler(`const body = await req.json(); let item = body.a; if (body.b) item = body.b; const parsed = BodySchema.safeParse(item); if (!parsed.success) return ${REFUSAL};`), errors },
    { name: "a second failed check", code: handler(`const env = BodySchema.safeParse(process.env); const parsed = BodySchema.safeParse(await req.json()); if (!env.success || !parsed.success) return ${REFUSAL};`), errors },
    { name: "path parameters of a context", code: `${HEAD}export async function GET(req: Request, context: Context) { const parsed = IdSchema.safeParse((await context.params).id); if (!parsed.success) return ${REFUSAL}; }`, errors },
    { name: "a comparison with false", code: handler(`const parsed = await BodySchema.safeParseAsync(await req.json()); if (parsed.success === false) return ${REFUSAL};`), errors },
    { name: "a further reason to refuse", code: handler(`const parsed = BodySchema.safeParse(await req.json()); if (!parsed.success || parsed.data.items.length === 0) return ${REFUSAL};`), errors },
    { name: "an arrow handler", code: `${HEAD}export const POST = async (request: Request) => { const parsed = BodySchema.safeParse(await request.json()); if (!parsed.success) return ${REFUSAL}; };`, errors },
    { name: "a Hono handler", code: honoRoute('if (!parsed.success) return c.json({ error: "bad" });'), errors },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-success-status-for-invalid-request"])).resolves.toBeGreaterThan(0);
});
