import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unguarded-origin-url-parse.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const HEAD = 'import { Hono, type Context } from "hono";\nconst SITE = "https://app.example.com";\nconst app = new Hono();\n';
const hono = (body: string): string => `${HEAD}app.use("*", async (c, next) => { ${body} await next(); });`;
const route = (body: string, type = "Request"): string => `export async function POST(request: ${type}) { ${body} return Response.json({}); }`;
const HONO_ORIGIN = 'c.req.header("origin")';
const FETCH_ORIGIN = 'request.headers.get("origin")';
const FORBID = "return new Response(null, { status: 403 });";
const THROWS = `if (origin !== null && new URL(origin).host !== request.headers.get("host")) ${FORBID}`;
const errors = [{ messageId: "throwingOrigin" as const }];

ruleTester().run("no-unguarded-origin-url-parse", rule, withDefaults({ filename: "src/routes.ts" }, {
  valid: [
    { name: "URL.parse", code: route(`const origin = ${FETCH_ORIGIN}; if (origin !== null && URL.parse(origin)?.host !== new URL(request.url).host) ${FORBID}`) },
    { name: "a test with canParse", code: route(`const origin = ${FETCH_ORIGIN}; if (origin !== null && (!URL.canParse(origin) || new URL(origin).host !== "a")) ${FORBID}`) },
    { name: "a parse in a try", code: route(`const origin = ${FETCH_ORIGIN}; try { ${THROWS} } catch { ${FORBID} }`) },
    { name: "an earlier parse in a try", code: route(`const origin = ${FETCH_ORIGIN}; try { new URL(origin); } catch { ${FORBID} } ${THROWS}`) },
    { name: "the text null refused", code: route(`const origin = ${FETCH_ORIGIN}; if (origin === "null") ${FORBID} ${THROWS}`) },
    { name: "the text null refused by a separate read", code: hono(`if (${HONO_ORIGIN} === "null") return c.body(null, 403); const host = new URL(${HONO_ORIGIN} ?? SITE).host;`) },
    { name: "the header given to a helper first", code: route(`const origin = ${FETCH_ORIGIN}; if (!isAllowed(origin)) ${FORBID} ${THROWS}`) },
    { name: "a constant with a fallback that is checked", code: route(`const raw = ${FETCH_ORIGIN}; const origin = raw ?? ""; if (!origin.startsWith("https://")) ${FORBID} ${THROWS}`) },
    { name: "a helper called in a try", code: `function sameOrigin(request: Request) { const origin = ${FETCH_ORIGIN}; return origin === null || new URL(origin).host === "a"; }\nexport function allowed(request: Request) { try { return sameOrigin(request); } catch { return false; } }` },
    { name: "a context given to an origin check", code: hono(`if (!isAllowedOrigin(c)) return c.body(null, 403); const host = new URL(${HONO_ORIGIN} ?? SITE).host;`) },
    { name: "headers given to an origin check", code: route(`guard.assertSameSite(request.headers); const origin = ${FETCH_ORIGIN}; ${THROWS}`) },
    { name: "a closure called in a try", code: route(`const origin = ${FETCH_ORIGIN}; const same = () => origin === null || new URL(origin).host === "a"; try { same(); } catch { ${FORBID} }`) },
    { name: "a helper whose promise is caught", code: `const same = async (request: Request) => new URL(${FETCH_ORIGIN} ?? "").host;\nexport const load = (request: Request) => same(request).catch(() => null);` },
    { name: "a try two calls up", code: `function host(request: Request) { return new URL(${FETCH_ORIGIN} ?? "").host; }\nfunction same(request: Request) { return host(request) === "a"; }\nexport function allowed(request: Request) { try { return same(request); } catch { return false; } }` },
    { name: "a base makes null a path", code: route(`const origin = ${FETCH_ORIGIN}; const url = new URL(origin ?? "/", request.url);`) },
    { name: "the URL of the request", code: route(`const same = ${FETCH_ORIGIN} === new URL(request.url).origin;`) },
    { name: "another header", code: `// Not "origin".\n${route(`const origin = request.headers.get("x-site"); ${THROWS}`)}` },
    { name: "a local URL class", code: `import { URL } from "./url";\n${route(`const origin = ${FETCH_ORIGIN}; ${THROWS}`)}` },
    { name: "a response header", code: `export function read(response: Response) { return new URL(response.headers.get("origin") ?? "").host; }` },
    { name: "a context of another router", code: `import { Router } from "other"; const app = new Router(); app.use((c) => new URL(${HONO_ORIGIN}).host);` },
    { name: "a variable that is assigned again", code: route(`let origin = ${FETCH_ORIGIN}; origin = clean(origin); ${THROWS}`) },
    { name: "a test file", filename: "src/routes.test.ts", code: route(`const origin = ${FETCH_ORIGIN}; ${THROWS}`) },
  ],
  invalid: [
    { name: "Hono middleware", code: hono(`const origin = ${HONO_ORIGIN}; if (origin !== undefined && new URL(origin).host !== new URL(c.req.url).host) return c.text("Bad origin", 403);`), errors },
    { name: "a typed Hono context and the raw request", code: `${HEAD}export const guard = (c: Context) => new URL(c.req.raw.headers.get("Origin") ?? SITE).host;`, errors },
    { name: "a Fetch route handler", code: route(`const origin = ${FETCH_ORIGIN}; const host = request.headers.get("host"); ${THROWS}`), errors },
    { name: "a Next.js request", code: `import type { NextRequest } from "next/server";\n${route(`const origin = ${FETCH_ORIGIN}; ${THROWS}`, "NextRequest")}`, errors },
    { name: "an imported URL class", code: `import { URL } from "node:url";\n${route(`const origin = ${FETCH_ORIGIN}; ${THROWS}`)}`, errors },
    { name: "only missing values refused", code: route(`const origin = ${FETCH_ORIGIN}; if (!origin) ${FORBID} if (typeof origin !== "string") ${FORBID} const host = origin ? new URL(origin).host : null;`), errors },
    { name: "only empty values refused", code: route(`const origin = ${FETCH_ORIGIN}; if (origin === "" || !Boolean(origin)) ${FORBID} const { host } = new URL(origin);`), errors },
    { name: "a request given to another helper", code: route(`const user = await requireUser(request); const origin = ${FETCH_ORIGIN}; ${THROWS}`), errors },
    { name: "a helper that calls itself", code: `export function host(request: Request): string { if (retry) return host(request); return new URL(${FETCH_ORIGIN} ?? "").host; }`, errors },
    { name: "a fallback that null does not reach", code: route(`const origin = ${FETCH_ORIGIN} || "https://app.example.com"; const { host } = new URL(origin);`), errors },
    { name: "a check after the parse", code: route(`const origin = ${FETCH_ORIGIN}; ${THROWS} if (origin === "null") ${FORBID}`), errors },
    { name: "a try without a catch", code: route(`const origin = ${FETCH_ORIGIN}; try { ${THROWS} } finally { done(); }`), errors },
    { name: "a parse in the catch block", code: route(`const origin = ${FETCH_ORIGIN}; try { await load(); } catch { ${THROWS} }`), errors },
    { name: "two parses", code: route(`const origin = ${FETCH_ORIGIN}!; const a = new URL(origin).host; const b = new URL(origin).protocol;`), errors: [...errors, ...errors] },
    { name: "a helper", code: `export function sameOrigin(request: Request): boolean { const origin = ${FETCH_ORIGIN}; return origin === null || new URL(origin).host === "a"; }`, errors },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unguarded-origin-url-parse"])).resolves.toBeGreaterThan(0);
});
