import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-content-length-only-body-limit.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const HEAD = 'import { Hono, type Context } from "hono";\nconst MAX = 65_536;\nconst app = new Hono();\n';
const hono = (body: string): string => `${HEAD}app.post("/x", async (c) => { ${body} });`;
const middleware = (body: string): string => `${HEAD}app.use("*", async (c, next) => { ${body} });`;
const route = (body: string, type = "Request"): string => `const MAX = 65_536;\nexport async function POST(request: ${type}) { ${body} }`;
const HONO_LENGTH = 'c.req.header("content-length")';
const FETCH_LENGTH = 'request.headers.get("content-length")';
const REFUSE = "return new Response(null, { status: 413 });";
const READ = "return Response.json(await request.text());";
const honoReport = (reader: string) => ({ messageId: "honoContext" as const, data: { reader } });
const fetchReport = (reader: string) => ({ messageId: "fetchRequest" as const, data: { reader } });

ruleTester().run("no-content-length-only-body-limit", rule, withDefaults({ filename: "src/routes.ts" }, {
  valid: [
    { name: "a stream that is counted", code: route(`if (Number(${FETCH_LENGTH} ?? "0") > MAX) ${REFUSE} return save(await readBounded(request.body, MAX));`) },
    { name: "a bounded Hono helper before next", code: middleware(`if (Number(${HONO_LENGTH} ?? "0") > MAX) return c.body(null, 413); await readBounded(c.req.raw, MAX); await next();`) },
    { name: "a context given to a helper before next", code: middleware(`if (Number(${HONO_LENGTH}) > MAX) return c.body(null, 413); await enforce(c); return next();`) },
    { name: "middleware that only reads the header", code: middleware(`if (Number(${HONO_LENGTH}) > MAX) return c.body(null, 413); return c.body(null, 204);`) },
    { name: "the Hono middleware", code: `import { bodyLimit } from "hono/body-limit";\n${hono(`if (Number(${HONO_LENGTH}) > MAX) return c.body(null, 413); return c.json(await c.req.text());`)}` },
    { name: "a missing header refused first", code: route(`const raw = ${FETCH_LENGTH}; if (raw === null) return new Response(null, { status: 411 }); if (Number(raw) > MAX) ${REFUSE} ${READ}`) },
    { name: "a missing header refused by a separate read", code: hono(`if (!${HONO_LENGTH}) return c.body(null, 411); if (Number(${HONO_LENGTH}) > MAX) return c.body(null, 413); return c.json(await c.req.text());`) },
    { name: "a missing header refused with has", code: route(`if (!request.headers.has("content-length")) return new Response(null, { status: 411 }); if (Number(${FETCH_LENGTH}) > MAX) ${REFUSE} ${READ}`) },
    { name: "NaN refused", code: hono(`const length = Number(${HONO_LENGTH}); if (!Number.isFinite(length) || length > MAX) return c.body(null, 413); return c.json(await c.req.text());`) },
    { name: "NaN refused with isNaN", code: route(`const length = Number.parseInt(${FETCH_LENGTH} ?? "", 10); if (Number.isNaN(length) || length > MAX) ${REFUSE} ${READ}`) },
    { name: "zero refused", code: route(`const length = Number(${FETCH_LENGTH}); if (length <= 0 || length > MAX) ${REFUSE} ${READ}`) },
    { name: "a fallback over the limit is unknown", code: route(`if (Number(${FETCH_LENGTH} ?? fallback) > MAX) ${REFUSE} ${READ}`) },
    { name: "a large fallback", code: route(`if (Number(${FETCH_LENGTH} ?? Number.POSITIVE_INFINITY) > MAX) ${REFUSE} ${READ}`) },
    { name: "a length that is only logged", code: route(`if (Number(${FETCH_LENGTH}) > MAX) console.warn("large"); ${READ}`) },
    { name: "a test for any body", code: route(`if (Number(${FETCH_LENGTH}) > 0) return save(1); ${READ}`) },
    { name: "a response from another server", code: `export async function load(response: Response) { if (Number(response.headers.get("content-length")) > 10) return null; return response.text(); }` },
    { name: "a local type named Request", code: `interface Request { headers: Headers; text(): Promise<string> }\n${route(`if (Number(${FETCH_LENGTH}) > MAX) ${REFUSE} ${READ}`)}` },
    { name: "a context of another router", code: `import { Router } from "other"; const app = new Router(); app.post("/", async (c) => { if (Number(${HONO_LENGTH}) > 10) return c.body(null, 413); return c.req.text(); });` },
    { name: "another header", code: `// Not content-length.\n${route(`if (Number(request.headers.get("x-size")) > MAX) ${REFUSE} ${READ}`)}` },
    { name: "a body read before the limit", code: route(`const text = await request.text(); if (Number(${FETCH_LENGTH}) > MAX) ${REFUSE} return Response.json(text);`) },
    { name: "a missing header refused with typeof", code: route(`const raw = ${FETCH_LENGTH}; if (typeof raw !== "string") return new Response(null, { status: 411 }); if (Number(raw) > MAX) ${REFUSE} ${READ}`) },
    { name: "a header checked by a pattern", code: route(`const raw = ${FETCH_LENGTH} ?? ""; if (!/^\\d+$/u.test(raw) || Number(raw) > MAX) ${REFUSE} ${READ}`) },
    { name: "a negated lower bound", code: route(`const length = Number(${FETCH_LENGTH}); if (!(length > 0) || length > MAX) ${REFUSE} ${READ}`) },
    { name: "a lower bound on the left", code: route(`const length = Number(${FETCH_LENGTH}); if (0 >= length || length > MAX) ${REFUSE} ${READ}`) },
    { name: "a named lower bound", code: route(`const length = Number(${FETCH_LENGTH}); if (length < MIN || length > MAX) ${REFUSE} ${READ}`) },
    { name: "a missing header refused in an else branch", code: route(`const raw = ${FETCH_LENGTH}; if (raw) { if (Number(raw) > MAX) ${REFUSE} } else { return new Response(null, { status: 411 }); } ${READ}`) },
    { name: "a schema for positive numbers", code: hono(`const length = z.coerce.number().positive().parse(${HONO_LENGTH} ?? "0"); if (length > MAX) return c.body(null, 413); return c.json(await c.req.text());`) },
    { name: "a clone that is counted", code: route(`if (Number(${FETCH_LENGTH}) > MAX) ${REFUSE} if (await exceeds(request.clone().body, MAX)) ${REFUSE} ${READ}`) },
    { name: "a helper that counts the request", code: route(`if (Number(${FETCH_LENGTH}) > MAX) ${REFUSE} if (!(await uploadWithinLimit(request))) ${REFUSE} ${READ}`) },
    { name: "a raw request replaced by a limited one", code: hono(`if (Number(${HONO_LENGTH}) > MAX) return c.body(null, 413); c.req.raw = limitRequest(c.req.raw, MAX); return c.json(await c.req.text());`) },
    { name: "a limit in another branch", code: route(`if (kind === "file") { if (Number(${FETCH_LENGTH}) > MAX) ${REFUSE} return save(1); } ${READ}`) },
    { name: "a test file", filename: "src/routes.test.ts", code: route(`if (Number(${FETCH_LENGTH}) > MAX) ${REFUSE} ${READ}`) },
  ],
  invalid: [
    { name: "a Hono handler", code: hono(`const length = Number(${HONO_LENGTH} ?? "0"); if (length > MAX) return c.body(null, 413); return c.json(await c.req.json());`), errors: [honoReport("json")] },
    { name: "a Hono header without a fallback", code: hono(`if (Number(${HONO_LENGTH}) > MAX) return c.body(null, 413); return c.json(await c.req.parseBody());`), errors: [honoReport("parseBody")] },
    { name: "the raw Hono request", code: `${HEAD}export async function save(c: Context) { if (MAX < Number(c.req.raw.headers.get("Content-Length"))) return c.body(null, 413); return c.json(await c.req.raw.text()); }`, errors: [honoReport("text")] },
    { name: "a schema with a numeric fallback", code: hono(`const length = LengthSchema.parse(${HONO_LENGTH} ?? "0"); if (length > MAX) return c.body(null, 413); return c.json(new Uint8Array(await c.req.arrayBuffer()));`), errors: [honoReport("arrayBuffer")] },
    { name: "Hono middleware", code: middleware(`if (Number(${HONO_LENGTH} ?? 0) > MAX) return c.body(null, 413); await next();`), errors: [honoReport("next")] },
    { name: "a finite test that a missing header passes", code: hono(`const length = Number(${HONO_LENGTH} ?? "0"); if (!Number.isFinite(length) || length < 0 || length > MAX) return c.body(null, 413); return c.json(await c.req.text());`), errors: [honoReport("text")] },
    { name: "a finite test that skips the limit", code: route(`const length = Number.parseInt(${FETCH_LENGTH} ?? "", 10); if (Number.isFinite(length) && length > MAX) ${REFUSE} ${READ}`), errors: [fetchReport("text")] },
    { name: "a header compared only when present", code: route(`const raw = ${FETCH_LENGTH}; if (raw !== null && Number(raw) > MAX) { ${REFUSE} } ${READ}`), errors: [fetchReport("text")] },
    { name: "a body measured after it is loaded", code: route(`if (Number(${FETCH_LENGTH} || 0) >= MAX) ${REFUSE} const raw = await request.text(); if (raw.length > MAX) ${REFUSE} return Response.json(raw);`), errors: [fetchReport("text")] },
    { name: "a refusal that cancels the stream and reports the length", code: route(`await requireUser(request); const length = Number(${FETCH_LENGTH} ?? 0); if (length > MAX) { await request.body?.cancel(); return Response.json({ length }, { status: 413 }); } ${READ}`), errors: [fetchReport("text")] },
    { name: "a Next.js upload that throws", code: `import type { NextRequest } from "next/server";\n${route(`if (+(${FETCH_LENGTH} ?? 0) > MAX) throw new Error("too large"); return save(await request.formData());`, "NextRequest")}`, errors: [fetchReport("formData")] },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-content-length-only-body-limit"])).resolves.toBeGreaterThan(0);
});
