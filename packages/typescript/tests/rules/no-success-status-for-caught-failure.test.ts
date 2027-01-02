import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-success-status-for-caught-failure.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const HEAD = 'import { NextResponse } from "next/server";\nconst NO_STORE = { "Cache-Control": "no-store" } as const;\n';
const FAILURE = 'NextResponse.json({ error: "unavailable", ok: false })';
const catching = (handling: string, work = "return NextResponse.json(await listOrders());"): string =>
  `${HEAD}export async function GET(request: Request) { try { ${work} } catch (error) { ${handling} } }`;
const honoRoute = (handling: string): string =>
  `import { Hono } from "hono";\nconst app = new Hono();\napp.get("/", async (c) => { try { return c.json(await listOrders(c.env.DB)); } catch (error) { ${handling} } });`;
const errors = [{ messageId: "successStatus" as const }];

ruleTester().run("no-success-status-for-caught-failure", rule, withDefaults({ filename: "app/api/orders/route.ts" }, {
  valid: [
    { name: "a server error", code: catching('return NextResponse.json({ ok: false }, { status: 500 });') },
    { name: "a status in a constant", code: `const DOWN = { status: 503 };\n${catching("return NextResponse.json({ ok: false }, DOWN);")}` },
    { name: "a status chosen by the error", code: catching("return NextResponse.json({ ok: false }, { status: statusOf(error) });") },
    { name: "options from elsewhere", code: catching("return NextResponse.json({ ok: false }, options);") },
    { name: "fallback data that reports no failure", code: catching("return NextResponse.json({ orders: [] });") },
    { name: "an empty error", code: catching("return NextResponse.json({ error: null, orders: [] });") },
    { name: "a partial success", code: catching('return NextResponse.json({ error: "stale", ok: true });') },
    { name: "a JSON-RPC error", code: catching('return NextResponse.json({ error: { code: -32603 }, id: null, jsonrpc: "2.0" });') },
    { name: "a local response helper", code: catching('return json({ error: "unavailable" });') },
    { name: "a known refusal", code: catching(`if (!(error instanceof SoldOut)) throw error; return ${FAILURE};`) },
    { name: "one kind of error only", code: catching(`if (error instanceof SoldOut) return ${FAILURE}; return NextResponse.json({ ok: false }, { status: 500 });`) },
    { name: "an answer outside a catch", code: `${HEAD}export async function GET() { if (!hasDatabase()) { return ${FAILURE}; } }` },
    { name: "an answer of a callback in the catch", code: catching(`return retry(() => { return ${FAILURE}; });`) },
    { name: "a tool that a voice agent calls", filename: "app/api/tools/[tool]/route.ts", code: catching(`return ${FAILURE};`) },
    { name: "a webhook", filename: "src/webhook.ts", code: catching(`return ${FAILURE};`) },
    { name: "a test server", filename: "app/api/orders/route.test.ts", code: catching(`return ${FAILURE};`) },
    { name: "a NextResponse of another module", code: catching(`return ${FAILURE};`).replace('"next/server"', '"./server"') },
    { name: "a Hono status argument", code: honoRoute("return c.json({ ok: false }, 500);") },
    { name: "a Hono status set before", code: honoRoute("c.status(500); return c.json({ ok: false });") },
    { name: "a json method of something else", code: catching("return cache.json({ ok: false });") },
  ],
  invalid: [
    { name: "no options", code: catching(`return ${FAILURE};`), errors },
    { name: "after a log", code: catching(`console.error("failed", error); return ${FAILURE};`), errors },
    { name: "options without a status", code: catching("return NextResponse.json({ ok: false }, { headers: NO_STORE });"), errors },
    { name: "an explicit 200", code: catching("return NextResponse.json({ success: false }, { status: 200 });"), errors },
    { name: "the text of the error", code: catching("return NextResponse.json({ error: String(error), orders: [] });"), errors },
    { name: "the global Response", code: catching('return Response.json({ error: "unavailable" });'), errors },
    { name: "a broken body", code: catching('return NextResponse.json({ error: "bad_json", ok: false });', "body = await request.json();"), errors },
    { name: "every error but a known one", code: catching(`if (error instanceof SoldOut) return NextResponse.json({}, { status: 409 }); return ${FAILURE};`), errors },
    { name: "a throw in a callback or a comment", code: catching(`later(() => { throw error; }); /* never throw here */ return ${FAILURE};`), errors },
    { name: "a catch without a binding", code: `${HEAD}export const GET = async () => { try { return NextResponse.json(await listOrders()); } catch { return ${FAILURE}; } };`, errors },
    { name: "a nested try", code: catching(`try { await release(); } catch { return ${FAILURE}; } return NextResponse.json({}, { status: 500 });`), errors },
    { name: "a Hono handler", code: honoRoute('return c.json({ ok: false, failure: "startFailed" });'), errors },
    { name: "a typed Hono answer", code: honoRoute("return c.json<StartResult>({ ok: false });"), errors },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-success-status-for-caught-failure"])).resolves.toBeGreaterThan(0);
});
