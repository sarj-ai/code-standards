import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unchecked-error-status-in-response.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const route = (body: string, prefix = ""): string =>
  `${prefix} export async function GET() { try { return Response.json(await load()); } catch (error) { ${body} } }`;
const answer = (status: string): string => `return Response.json({ error: "Failed" }, { headers, status: ${status} });`;
const reported = (call = "details(error)", fallback = "500") => [{ messageId: "uncheckedStatus", data: { call, fallback } }];

const KEYED = "{ headers: { Authorization: `Bearer ${process.env.API_KEY}` } }";
const REFUSED = 'return Response.json({ error: "Failed" }, { status: res.status });';
const FAILS = `if (!res.ok) { ${REFUSED} }`;
const proxy = (body: string, { init = KEYED, before = "", prefix = "", url = "URL" } = {}): string =>
  `${prefix} export async function POST(request) { ${before} const res = await fetch(${url}, ${init}); ${body} return Response.json({ done: true }); }`;
const withKey = (value: string, before = "", prefix = ""): string =>
  proxy(FAILS, { init: `{ headers: { "x-api-key": ${value} } }`, before, prefix });
const upstream = (response = "res") => [{ messageId: "upstreamStatus", data: { response } }];

ruleTester().run("no-unchecked-error-status-in-response", rule, {
  valid: [
    { name: "a helper returns a checked status", code: route(answer("failureStatus(error)")) },
    { name: "the range is checked in place", code: route(`const status = details(error)?.status ?? 500; ${answer("status >= 400 && status < 600 ? status : 500")}`) },
    { name: "a second use of the status can be the check", code: route(`const status = details(error)?.status ?? 500; if (status < 400) throw error; ${answer("status")}`) },
    { name: "the description's status is compared", code: route(`const failure = details(error); if (failure && failure.status < 400) throw error; ${answer("failure?.status ?? 500")}`) },
    { name: "the description's response is read", code: route(`const failure = details(error); if (failure?.response.ok) throw error; ${answer("failure?.status ?? 500")}`) },
    { name: "the description is passed on", code: route(`const failure = details(error); assertFailure(failure); ${answer("failure?.status ?? 500")}`) },
    { name: "a guard sees the error first", code: route(`if (!isFailureReply(error)) throw error; ${answer("details(error)?.status ?? 500")}`) },
    { name: "the error's own status is typed by its class", code: route(answer("error instanceof HttpError ? (error.status ?? 502) : 502")) },
    { name: "a condition other than instanceof can be the check", code: route(answer("isFailureReply(error) ? (details(error)?.status ?? 500) : 500")) },
    { name: "the status is stored, not answered", code: route("report({ status: details(error)?.status ?? 500 }); throw error;") },
    { name: "the status is in the body", code: route('return Response.json({ status: details(error)?.status ?? 500 }, { status: 500 });') },
    { name: "the value describes a reply, not a caught error", code: "export function relay(reply) { return Response.json({}, { status: details(reply)?.status ?? 500 }); }" },
    { name: "the fallback is not a failure status", code: route(answer("details(error)?.status ?? 200")) },
    { name: "the fallback is not a literal", code: route(answer("details(error)?.status ?? DEFAULT_STATUS")) },
    { name: "a later spread can replace the status", code: route('return Response.json({}, { status: details(error)?.status ?? 500, ...options });') },
    { name: "a local Response is another type", code: route(answer("details(error)?.status ?? 500"), 'import { Response } from "./response";') },
    { name: "the caught error is replaced", code: route(`error = normalize(error); ${answer("details(error)?.status ?? 500")}`) },
    { name: "tests are skipped", code: route(answer("details(error)?.status ?? 500")), filename: "src/route.test.ts" },
    { name: "generated files are skipped", code: route(answer("details(error)?.status ?? 500")), filename: "src/generated/route.ts" },
    { name: "the provider's body is streamed", code: proxy("if (!res.ok) { return new Response(res.body, { status: res.status }); }") },
    { name: "the provider's text is the whole body", code: proxy("if (!res.ok) { return new Response(await res.text(), { status: res.status }); }") },
    { name: "the provider's parsed body is returned whole", code: proxy("const data = await res.json(); if (!res.ok) { return Response.json(data, { status: res.status }); }") },
    { name: "a copy of the provider's body is a relay", code: proxy("const data = await res.json(); if (!res.ok) { return Response.json({ ...data }, { status: res.status }); }") },
    { name: "the provider's body is serialized again", code: proxy("const data = await res.json(); if (!res.ok) { return new Response(JSON.stringify(data), { status: res.status }); }") },
    { name: "the answer does not repeat the status", code: proxy('if (!res.ok) { return Response.json({ error: "Failed", status: res.status }, { status: 502 }); }') },
    { name: "the fetch has no credential", code: proxy(FAILS, { init: '{ headers: { "content-type": "application/json" } }' }) },
    { name: "the fetch has no options", code: proxy(FAILS, { init: "undefined" }) },
    { name: "the caller's header is forwarded", code: withKey('request.headers.get("x-api-key")') },
    { name: "the caller's header is forwarded through a const", code: withKey("key", 'const key = request.headers.get("x-api-key");') },
    { name: "the caller's header is preferred to the server's key", code: withKey('request.headers.get("x-api-key") ?? process.env.API_KEY') },
    { name: "the caller's cookie goes with the server's key", code: proxy(FAILS, { init: '{ headers: { apikey: process.env.API_KEY, cookie: request.headers.get("cookie") } }' }) },
    { name: "the token is in a cookie", code: withKey("token", 'const token = (await cookies()).get("TOKEN")?.value;') },
    { name: "the token is in the headers of the request", code: withKey("token", 'const token = (await headers()).get("TOKEN");') },
    { name: "the token is in the user's session", code: withKey("session.accessToken", "const session = await getSession();") },
    { name: "the token comes from another reply", code: withKey("grant.access_token", "const reply = await fetch(TOKEN_URL); const grant = await reply.json();") },
    { name: "the key is a parameter", code: `export async function call(key) { const res = await fetch(URL, { headers: { "x-api-key": key } }); ${FAILS} }` },
    { name: "the caller's key is in the URL", code: proxy(FAILS, { init: "{}", before: 'const key = request.headers.get("key");', url: "`https://api.example.com/v1?key=${key}`" }) },
    { name: "a particular status is answered earlier", code: proxy(`if (res.status === 429) { return Response.json({}, { status: 503 }); } ${FAILS}`) },
    { name: "a particular status is mapped in the answer", code: proxy('if (!res.ok) { return Response.json({ error: "Failed" }, { status: res.status === 401 ? 502 : res.status }); }') },
    { name: "server failures are mapped in the answer", code: proxy('if (!res.ok) { return Response.json({ error: "Failed" }, { status: res.status >= 500 ? 502 : res.status }); }') },
    { name: "a switch reads the status", code: proxy(`switch (res.status) { case 401: throw new Error("key"); } ${FAILS}`) },
    { name: "a Set lists the statuses to pass on", code: proxy('if (!res.ok) { return Response.json({ error: "Failed" }, { status: PASSED.has(res.status) ? res.status : 502 }); }') },
    { name: "a table reads the status", code: proxy('if (!res.ok) { return Response.json({ error: TEXTS[res.status] }, { status: res.status }); }') },
    { name: "a const of the status is compared", code: proxy('const status = res.status; if (status === 401) throw new Error("key"); if (!res.ok) { return Response.json({ error: "Failed" }, { status }); }') },
    { name: "the response is destructured", code: proxy(`const { status } = res; if (status === 401) throw new Error("key"); ${FAILS}`) },
    { name: "a helper receives the response", code: proxy(`await rejectRefusals(res); ${FAILS}`) },
    { name: "a helper in the file reads more than the body", code: proxy(`await check(res); ${FAILS}`, { prefix: 'async function check(reply) { if (reply.status === 401) throw new Error(await reply.text()); }' }) },
    { name: "a helper receives the status", code: proxy('if (!res.ok) { return Response.json({ error: describe(res.status) }, { status: res.status }); }') },
    { name: "a success answer repeats the status", code: proxy("return Response.json({ id: 1 }, { status: res.status });") },
    { name: "the failures have left before the answer", code: proxy('if (!res.ok) { throw new Error("Failed"); } return Response.json({ id: 1 }, { status: res.status });') },
    { name: "the answer is in the success branch", code: proxy("if (res.ok) { return Response.json({ id: 1 }, { status: res.status }); }") },
    { name: "the response is replaced after the check", code: `export async function GET() { let res = await fetch(URL, ${KEYED}); if (!res.ok) { res = await fetch(URL, ${KEYED}); ${REFUSED} } }` },
    { name: "one assignment is not a fetch", code: `export async function GET() { let res = await fetch(URL, ${KEYED}); if (!res.ok) res = await readCache(); ${FAILS} }` },
    { name: "one fetch has no credential", code: `export async function GET(flag) { let res; if (flag) { res = await fetch(URL, ${KEYED}); } else { res = await fetch(URL); } ${FAILS} }` },
    { name: "a service binding is this project's own", code: `export async function GET(request, env) { const res = await env.API.fetch(URL, ${KEYED}); ${FAILS} }` },
    { name: "an own helper made the response", code: `export async function GET() { const res = await callProvider(URL, ${KEYED}); ${FAILS} }` },
    { name: "a local fetch is not the global one", code: proxy(FAILS, { prefix: 'import { fetch } from "./client";' }) },
    { name: "a user's token is read from a store", code: `export default { async fetch(request, env) { const token = await env.TOKENS.get(userId(request)); const res = await fetch(URL, { headers: { Authorization: \`Bearer \${token}\` } }); ${FAILS} } };` },
    { name: "a user's connection is looked up", code: withKey("connection.token", 'const connection = await findConnection("GITHUB", request.userId);') },
    { name: "a user's token is in a table", code: withKey("grants[sessionId]", "const sessionId = request.sessionId;", "const grants = {};") },
    { name: "the caller's key replaces the server's", code: proxy(FAILS, { init: "{ headers }", before: 'const headers = { "x-api-key": process.env.API_KEY }; headers["x-api-key"] = request.key;' }) },
    { name: "a spread of the caller's headers can replace the key", code: proxy(FAILS, { init: '{ headers: { "x-api-key": process.env.API_KEY, ...credentials(request) } }' }) },
    { name: "the failures leave after a success answer", code: proxy('if (res.status === 200) return Response.json({}); if (!res.ok) throw new Error("Failed"); return Response.json({ id: 1 }, { status: res.status });') },
    { name: "the answer is in the branch without failures", code: proxy('if (res.ok && request.brief) return Response.json({}); if (!res.ok) { throw new Error("Failed"); } else { return Response.json({ id: 1 }, { status: res.status }); }') },
    { name: "the failures leave inside a try", code: proxy('if (res.ok && request.brief) return Response.json({}); try { if (!res.ok || request.late) throw new Error("Failed"); return Response.json({ id: 1 }, { status: res.status }); } finally { done(); }') },
    { name: "the caller's key is set later", code: proxy(FAILS, { init: "{ headers }", before: 'const headers = new Headers({ "x-api-key": process.env.API_KEY }); headers.set("x-api-key", request.key);' }) },
    { name: "the caller's key is set through the options", code: proxy(FAILS, { init: "init", before: 'const init = { headers: { "x-api-key": process.env.API_KEY } }; init.headers["x-api-key"] = request.key;' }) },
    { name: "the caller's key is set behind a cast", code: proxy(FAILS, { init: "{ headers }", before: 'const headers = { "x-api-key": process.env.API_KEY }; (headers as Any)["x-api-key"] = request.key;' }) },
    { name: "the caller's headers are assigned later", code: proxy(FAILS, { init: "{ headers }", before: 'const headers = { "x-api-key": process.env.API_KEY }; Object.assign(headers, request.extra);' }) },
    { name: "tests may repeat a provider's status", code: proxy(FAILS), filename: "src/route.test.ts" },
  ],
  invalid: [
    { name: "reports the status of a described error", code: route(answer("details(error)?.status ?? 500")), errors: reported() },
    { name: "reports the || form and a method", code: route(answer("errors.details(error).status || 502")), errors: reported("errors.details(error)", "502") },
    { name: "follows a constant for the description", code: route(`const failure = details(error); ${answer("failure?.status ?? 500")}`), errors: reported() },
    { name: "follows a constant for the status", code: route(`const status = details(error)?.status ?? 500; return Response.json({}, { status });`), errors: reported() },
    { name: "a null check of the description is no range check", code: route(`const failure = details(error); const text = failure === null ? "Offline" : failure.statusText; return Response.json({ text }, { status: failure?.status ?? 500 });`), errors: reported() },
    { name: "reads both branches of instanceof", code: route(answer("error instanceof SyntaxError ? 400 : (details(error)?.status ?? 500)")), errors: reported() },
    { name: "an instanceof guard for another error is no range check", code: route(`if (error instanceof SyntaxError) { return badRequest(); } ${answer("details(error)?.status ?? 500")}`), errors: reported() },
    { name: "reports the constructor", code: route("return new Response(null, { status: details(error)?.status ?? 500 });"), errors: reported() },
    { name: "reports NextResponse", code: route("return NextResponse.json({}, { status: details(error)?.status ?? 500 });", 'import { NextResponse } from "next/server";'), errors: reported() },
    { name: "reports a type assertion", code: route(answer("(details(error) as Failure | null)?.status ?? 500")), errors: reported() },
    { name: "reports a provider's status after !ok", code: proxy(FAILS), errors: upstream() },
    { name: "reports a let that is assigned in try", code: `export async function GET() { let reply; try { reply = await fetch(URL, ${KEYED}); } catch { return Response.json({}, { status: 502 }); } if (!reply.ok) return Response.json({ error: "Failed" }, { status: reply.status }); }`, errors: upstream("reply") },
    { name: "reports a let that is assigned in two branches", code: `export async function GET(flag) { let res = null; if (flag) { res = await fetch(URL, ${KEYED}); } else { res = await fetch(OTHER, ${KEYED}); } ${FAILS} }`, errors: upstream() },
    { name: "reports a key beside a const of plain headers", code: proxy(FAILS, { init: '{ headers: { ...JSON_HEADERS, "x-api-key": process.env.API_KEY } }', prefix: 'const JSON_HEADERS = { accept: "application/json" };' }), errors: upstream() },
    { name: "reports after a success answer", code: proxy(`if (res.ok) return Response.json({}); ${REFUSED}`), errors: upstream() },
    { name: "reports a status that a variable repeats in a circle", code: proxy(`var s = res.status || s; ${FAILS}`), errors: upstream() },
    { name: "reports after an exit for some failures", code: proxy(`if (res.ok) return Response.json({}); if (!res.ok && cached) return Response.json(cached); ${REFUSED}`), errors: upstream() },
    { name: "reports a failure check that reads a const twice", code: proxy(`const good = res.ok; if ((good && !request.id) || !good) { ${REFUSED} }`), errors: upstream() },
    { name: "reports basic authentication", code: withKey('Buffer.from(`${process.env.API_USER}:${process.env.API_KEY}`).toString("base64")'), errors: upstream() },
    { name: "reports when another header is added later", code: proxy(FAILS, { init: "{ headers }", before: 'const headers = { "x-api-key": process.env.API_KEY }; headers["content-type"] = "application/json";' }), errors: upstream() },
    { name: "reports NextResponse.json", code: proxy('if (!res.ok) return NextResponse.json({ error: "Failed" }, { status: res.status });', { prefix: 'import { NextResponse } from "next/server";' }), errors: upstream() },
    { name: "reports serialized JSON", code: proxy('if (!res.ok) return new Response(JSON.stringify({ error: "Failed" }), { status: res.status });'), errors: upstream() },
    { name: "reports a Hono context", code: `import { Hono } from "hono"; const app = new Hono(); app.get("/", async (c) => { const res = await fetch(URL, { headers: { "x-api-key": c.env.API_KEY } }); if (!res.ok) return c.json({ error: "Failed" }, res.status); return c.json({}); });`, errors: upstream() },
    { name: "a fallback with || replaces no refusal", code: proxy('if (!res.ok) return Response.json({ error: "Failed" }, { status: res.status || 502 });'), errors: upstream() },
    { name: "a fallback with ?? replaces no refusal", code: proxy('if (!res.ok) return Response.json({ error: "Failed" }, { status: res?.status ?? 502 });'), errors: upstream() },
    { name: "follows a const for the provider's status", code: proxy('const status = res.status; if (!res.ok) return Response.json({ error: "Failed" }, { status });'), errors: upstream() },
    { name: "reports the failure branch of ok once", code: proxy('if (!res.ok || !(await res.json()).id) return Response.json({ error: "Failed" }, { status: res.ok ? 502 : res.status });'), errors: upstream() },
    { name: "a comparison with 400 only separates success from failure", code: proxy('return Response.json({ error: "Failed" }, { status: res.status < 400 ? 502 : res.status });'), errors: upstream() },
    { name: "reports after status >= 400", code: proxy(`if (res.status >= 400) { ${REFUSED} }`), errors: upstream() },
    { name: "reports after status !== 200", code: proxy(`if (res.status !== 200) { ${REFUSED} }`), errors: upstream() },
    { name: "reports in the else branch of ok", code: proxy(`if (res.ok) { await save(); } else { ${REFUSED} }`), errors: upstream() },
    { name: "reports after the success has returned", code: proxy(`if (res.ok) { return Response.json(await res.json()); } ${REFUSED}`), errors: upstream() },
    { name: "a log, a text and a thrown error examine no status", code: proxy(`if (flag) throw new Failure(res.status); console.error("Failed", res.status); logger.warn({ status: res.status }); const text = \`Failed: \${res.status}\`; ${FAILS}`), errors: upstream() },
    { name: "a helper in the file only reads the body", code: proxy(`const data = await readBody(res); ${FAILS}`, { prefix: "async function readBody(reply) { return JSON.parse(await reply.text()); }" }), errors: upstream() },
    { name: "a later comparison is not reached", code: proxy(`${FAILS} if (res.status === 204) return Response.json({});`), errors: upstream() },
    { name: "follows const options and headers", code: proxy(FAILS, { before: 'const shared = { "xi-api-key": process.env.API_KEY }; const headers = { accept: "text/plain", ...shared }; const options = { headers };', init: "options" }), errors: upstream() },
    { name: "reads new Headers", code: proxy(FAILS, { init: '{ headers: new Headers({ "api-key": process.env.API_KEY }) }' }), errors: upstream() },
    { name: "reads a key in the URL", code: proxy(FAILS, { init: "{}", url: "`https://api.example.com/v1?key=${encodeURIComponent(process.env.API_KEY)}`" }), errors: upstream() },
    { name: "reads a key from an environment helper", code: withKey("key", 'const key = readValue("API_KEY");'), errors: upstream() },
    { name: "reads a key from imported settings", code: withKey("settings.apiKey.trim()", "const settings = SETTINGS;", 'import { SETTINGS } from "./settings";'), errors: upstream() },
    { name: "reads a key from a settings loader", code: withKey("apiKey", "const { apiKey } = await loadSettings();"), errors: upstream() },
    { name: "reads a key from a module variable", code: withKey("KEY", "", "const KEY = load();"), errors: upstream() },
    { name: "reads a key that is assigned later", code: withKey('key ? key : "none"', 'let key = ""; key = process.env.API_KEY || "test";'), errors: upstream() },
    { name: "the caller's data in the body is no credential", code: proxy(FAILS, { init: '{ method: "POST", body: await request.text(), headers: { authorization: "Basic " + btoa(process.env.API_KEY), "x-request-id": request.headers.get("x-request-id") } }' }), errors: upstream() },
  ],
});

it("answers 200 for an unreadable 200 reply until the status is checked", () => {
  const unreadable: { readonly status: number } | null = { status: 200 };

  expect(Response.json({ error: "Failed" }, { status: unreadable?.status ?? 500 }).ok).toBe(true);
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unchecked-error-status-in-response"])).resolves.toBeGreaterThan(0);
});
