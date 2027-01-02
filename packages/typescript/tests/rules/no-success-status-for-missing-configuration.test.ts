import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-success-status-for-missing-configuration.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const FAILURE = 'NextResponse.json({ error: "unavailable", ok: false })';
const route = (work: string): string =>
  `import { NextResponse } from "next/server";\nexport async function POST(request: Request) { ${work} return NextResponse.json({ ok: true }); }`;
const when = (condition: string, before = ""): string => route(`${before} if (${condition}) return ${FAILURE};`);
const honoRoute = (work: string): string =>
  `import { Hono } from "hono";\nconst app = new Hono();\napp.get("/", async (c) => { ${work} return c.json({ ok: true }); });`;
const errors = [{ messageId: "successStatus" as const }];

ruleTester().run("no-success-status-for-missing-configuration", rule, withDefaults({ filename: "app/api/orders/route.ts" }, {
  valid: [
    { name: "a server error", code: route("if (!hasDB()) return NextResponse.json({ ok: false }, { status: 503 });") },
    { name: "fallback data that reports no failure", code: route("if (!hasDB()) return NextResponse.json({ orders: [] });") },
    { name: "a database that is there", code: when("hasDB()") },
    { name: "a setting that is there", code: when("process.env.READ_ONLY") },
    { name: "a doubled negation", code: when("!!process.env.READ_ONLY") },
    { name: "a setting compared with a value", code: when('process.env.MODE === "demo"') },
    { name: "a setting that must be absent", code: when("process.env.READ_ONLY !== undefined") },
    { name: "a missing field of the request", code: when("!body.room", "const body = await request.json();") },
    { name: "a row that was not found", code: when("order === null", "const order = await findOrder(getDB(), request.url);") },
    { name: "a refusal by a limit", code: when("!(await claimSession(process.env.DB, request.url))") },
    { name: "a secret that the request must match", code: when("!isSame(process.env.TOOL_SECRET, request.headers.get('x-secret'))") },
    { name: "other state of the server", code: when("!isOpen()") },
    { name: "a function whose name only contains env", code: when("!openEnvelope(request.url)") },
    { name: "a setting with a value from the request as fallback", code: when("!key", "const key = process.env.KEY ?? request.headers.get('x-key');") },
    { name: "the settings of a record", code: when("config === null", "const config = await user.getConfig();") },
    { name: "an answer in the else branch", code: route(`if (!hasDB()) { start(); } else { return ${FAILURE}; }`) },
    { name: "a session that was not found", code: honoRoute('const session = await c.env.SESSIONS.get(c.req.query("id")); if (!session) return c.json({ error: "session_not_found" });') },
    { name: "a limit that was reached", code: honoRoute('const { success } = await c.env.LIMITER.limit({ key }); const result = await env.LIMITER.limit({ key }); if (!result.success) return c.json({ error: "slow_down" });') },
    { name: "a service that refused", code: when("!reply.ok", "const reply = await env.API.fetch(request);") },
    { name: "a permission", code: when("!(await canWriteCredentials())") },
    { name: "a check of a credential", code: when("!(await verifyApiKey())") },
    { name: "a validation of a credential", code: when("!validateApiKey() || !hasValidApiKey()") },
    { name: "a switch", code: when("!process.env.ENABLE_SIGNUP") },
    { name: "a switch read by name", code: when('!on || !serverEnv.read("FEATURE_CALLS")', 'const on = getEnvVar("CALLS_ENABLED");') },
    { name: "the development mode", code: when("!import.meta.env.DEV") },
    { name: "an address that is not allowed", code: when('!process.env.ORIGINS.split(",").includes(origin)') },
    { name: "an env field of the request", code: when("!body.env.name || !parseEnv(body.text)", "const body = await request.json();") },
    { name: "constants that repeat each other", code: when("!a40", `const a0 = process.env.KEY; ${Array.from({ length: 40 }, (_, index) => `const a${index + 1} = a${index} || a${index};`).join(" ")}`) },
    { name: "a webhook", filename: "app/api/webhook/route.ts", code: when("!hasDB()") },
    { name: "a test server", filename: "app/api/orders/route.test.ts", code: when("!hasDB()") },
    { name: "a Hono status argument", code: honoRoute("if (!c.env.DB) return c.json({ ok: false }, 503);") },
  ],
  invalid: [
    { name: "a database check", code: when("!hasDB()"), errors },
    { name: "a block with a log", code: route(`if (!hasDB()) { console.error("no database"); return ${FAILURE}; }`), errors },
    { name: "an explicit 200", code: route("if (!hasDB()) return NextResponse.json({ ok: false }, { status: 200 });"), errors },
    { name: "a database in a constant", code: when("db === null", "const db = await readyDB();"), errors },
    { name: "a configured service", code: when("isGeminiConfigured() === false"), errors },
    { name: "a variable of the process", code: when("process.env.API_KEY === undefined"), errors },
    { name: "a trimmed variable", code: when('key === ""', 'const key = (process.env.API_KEY ?? "").trim();'), errors },
    { name: "one of two variables", code: when("!id", "const id = env('WEB_ID') || env('PHONE_ID');"), errors },
    { name: "a reader with a computed name", code: when("!id", "const id = getEnvVar(IDS[body.agent]);"), errors },
    { name: "a reader with a method", code: when("!key.found", 'const key = await serverEnv.read("API_KEY");'), errors },
    { name: "a check of a variable", code: when("!isReal(key)", "const key = env('API_KEY');"), errors },
    { name: "a parsed variable", code: when("!key.success", "const key = KeySchema.safeParse(platformApiKey());"), errors },
    { name: "a setting or a wrong request", code: when("!parsed.success || db === null", "const parsed = Body.safeParse(await request.json()); const db = getDB();"), errors },
    { name: "a negated pair", code: when("!(apiKey && body.id)", "const apiKey = process.env.API_KEY;"), errors },
    { name: "a Hono binding", code: honoRoute("if (!c.env.DB) return c.json({ ok: false });"), errors },
    { name: "an imported environment", code: honoRoute('if (env.DB == null) return c.json({ error: "no_database" });'), errors },
    { name: "a Cloudflare binding", code: when("!db", "const db = getCloudflareContext().env.DB;"), errors },
    { name: "a route about webhooks", filename: "app/api/admin/ensure-webhook/route.ts", code: when("!hasDB()"), errors },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-success-status-for-missing-configuration"])).resolves.toBeGreaterThan(0);
});
