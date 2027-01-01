// vitest: shared-module-graph
import { expect, it } from "vitest";

import rule from "../../src/rules/require-fetch-timeout.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();

function withHeaderDeadline(body: string, setup = "const c = new AbortController(); const t = setTimeout(() => c.abort(), 5000);"): string {
  return `async function load(url: string) { ${setup} ${body} }`;
}

const REQUIRE_FETCH_TIMEOUT_DOCUMENTATION = {
  examples: [
    { files: [{ source: "await fetch(url, { signal: AbortSignal.timeout(5000) });" }] },
    { files: [{ source: "await fetch('https://api.example.com/items');" }] },
  ],
} as const;

RULE_TESTER.run("require-fetch-timeout", rule, {
  valid: [
    { name: "a computed signal retains cancellation", code: "const key='signal'; fetch('/x', {[key]: controller.signal});" },
    { name: "a reassigned computed key is unknown", code: "let key='signal'; key=other; fetch('/x', {[key]: null});" },
    { name: "a shadowed computed key is unknown", code: "const key='signal'; function send(key) { fetch('/x', {[key]: null}); }" },
    { name: "a Symbol key is unknown", code: "fetch('/x', {[Symbol('signal')]: null});" },
    { name: "a call-derived key is unknown", code: "fetch('/x', {[key()]: null});" },
    { name: "a later computed signal overrides null", code: "const key='signal'; fetch('/x', {signal: null, [key]: controller.signal});" },
    { name: "a later unknown spread overrides computed null", code: "fetch('/x', {[`signal`]: null, ...options});" },
    { name: "a computed undefined preserves a forwarded Request signal", code: "fetch(new Request('/x'), {[`signal`]: undefined});" },
    { name: "a computed null cannot prove safety through an accessor", code: "fetch('/x', {[`signal`]: null, get headers() { return {}; }});" },
    { name: "a computed null cannot prove safety through an unknown prototype", code: "fetch('/x', {__proto__: prototype, [`signal`]: null});" },
    { name: "native fetch alias retains a cancellation signal", code: "const { fetch: request } = globalThis; request('/items', { signal: controller.signal });" },
    { name: "local global receiver is opaque", code: "function run(globalThis) { const { fetch: request } = globalThis; request('/items'); }" },
    { name: "unknown computed global property is opaque", code: "globalThis[key]('/items');" },
    { name: "a defaulted destructuring binding is opaque", code: "const { fetch: request = client } = globalThis; request('/items');" },
    { name: "an imported fetch alias is opaque", code: "import { fetch as request } from './transport'; request('/items');" },
    { name: "a reassigned local fetch alias is opaque", code: "let request = globalThis.fetch; request = client; request('/items');" },

    ...([
      ["a request builder", 'fetch(buildRequest("/x"));'],
      ["a request builder that also names the URL", 'fetch(urlRequest("/x"));'],
      ["an opaque helper", 'fetch(signed("/x"));'],
      ["a URL helper with an init", 'fetch(withBase("/x", { signal }));'],
      ["a URL helper without a literal path", "fetch(withBase(input));"],
      ["a URL helper with other text", 'fetch(withBase("items/1"));'],
      ["a URL helper without an argument", "fetch(withBase());"],
      ["a helper with a URL word inside another word", 'fetch(withSecurity("/x")); fetch(supabaseCall("/x")); fetch(withBaseline("/x"));'],
      ["a parameter of another type", "function send(input: RequestInfo) { return fetch(input); }"],
      ["a parameter that may be a Request", "function send(input: string | Request) { return fetch(input); }"],
      ["a parameter without a type", "function send(url) { return fetch(url); }"],
      ["a parameter of a local URL type", "import type { URL } from './signed'; function send(url: URL) { return fetch(url); }"],
      ["a local URL helper that returns a Request", 'function withBase(path: string) { return new Request(path); } fetch(withBase("/x"));'],
      ["a local const helper that returns a Request", 'const withBase = (path: string): Request => new Request(path); fetch(withBase("/x"));'],
      ["a local function expression that returns a Request", 'const withBase = function (path: string): Request { return new Request(path); }; fetch(withBase("/x"));'],
      ["a local String", "function send(String) { fetch(String(target)); }"],
      ["an opaque const", "const request = build(); fetch(request);"],
      ["a reassignable binding", 'let target = "/x"; target = request; fetch(target);'],
      ["another member", "fetch(event.request);"],
      ["another operator", "fetch(request || fallback);"],
      ["a bounded built URL", 'fetch(withBase("/x"), { signal: AbortSignal.timeout(5000) });'],
    ] as const).map(([name, code]) => ({ name: `may forward a Request: ${name}`, code })),
    ...([
      ["a caller passes a signal", 'function api(path: string, init?: RequestInit) { return fetch(path, init); } api("/x"); api("/y", { signal });'],
      ["a caller passes an unknown init", 'function api(path: string, init?: RequestInit) { return fetch(path, { ...init }); } api("/x", options);'],
      ["a caller spreads an unknown init", 'function api(path: string, init?: RequestInit) { return fetch(path, init); } api("/x", { ...options });'],
      ["the helper is exported", 'export function api(path: string, init?: RequestInit) { return fetch(path, init); } api("/x");'],
      ["the helper is exported by name", 'function api(path: string, init?: RequestInit) { return fetch(path, init); } api("/x"); export { api };'],
      ["the helper is passed on", 'function api(path: string, init?: RequestInit) { return fetch(path, init); } api("/x"); use(api);'],
      ["the helper is never called", "function api(path: string, init?: RequestInit) { return fetch(path, init); }"],
      ["the init has a default", 'function api(path: string, init: RequestInit = { signal }) { return fetch(path, init); } api("/x");'],
      ["the helper adds a signal", 'function api(path: string, init: RequestInit) { init.signal = signal; return fetch(path, init); } api("/x", {});'],
      ["the helper replaces the init", 'function api(path: string, init?: RequestInit) { init = bounded(); return fetch(path, init); } api("/x");'],
      ["another function gets the init", 'function api(path: string, init: RequestInit) { bound(init); return fetch(path, init); } api("/x", {});'],
      ["a local function adds a signal", 'function bound(init: RequestInit) { init.signal = signal; } function api(path: string, init: RequestInit) { bound(init); return fetch(path, init); } api("/x", {});'],
      ["a local function passes the init on", 'function keep(init: RequestInit) {} function log(init: RequestInit) { keep(init); } function api(path: string, init: RequestInit) { log(init); return fetch(path, init); } api("/x", {});'],
      ["the input may be a Request", "function api(input: RequestInfo, init?: RequestInit) { return fetch(input, init); } api(request);"],
      ["the input is untyped", "function api(input, init) { return fetch(input, init); } api(request);"],
      ["the input is built by an opaque helper", 'function api(path: string, init?: RequestInit) { return fetch(signed(path), init); } api("/x");'],
      ["the input is a member", 'function api(context: Context, init?: RequestInit) { return fetch(context.request, init); } api(context);'],
      ["the helper has its own signal", 'function api(path: string, init?: RequestInit) { return fetch(path, { ...init, signal: AbortSignal.timeout(5000) }); } api("/x");'],
      ["the helper handles a missing signal", 'async function api(path: string, init?: RequestInit) { if (init?.signal) return fetch(path, init); return fetch(path, { ...init, signal: AbortSignal.timeout(5000) }); } api("/x");'],
      ["a this parameter shifts the arguments", 'function api(this: void, path: string, init?: RequestInit) { return fetch(path, init); } api("/x", { signal });'],
      ["more than three functions pass it on", 'function a(path: string, init?: RequestInit) { return fetch(path, init); } function b(path: string, init?: RequestInit) { return a(path, { ...init }); } function c(path: string, init?: RequestInit) { return b(path, { ...init }); } function d(path: string, init?: RequestInit) { return c(path, { ...init }); } d("/x");'],
      ["the init is destructured", 'function api(path: string, { init }: Options) { return fetch(path, init); } api("/x", {});'],
      ["a callback gets the init", 'function api(path: string, init: RequestInit, prepare: (init: RequestInit) => void) { prepare(init); return fetch(path, init); } api("/x", {}, (init) => { init.signal = signal; });'],
      ["a reassignable function gets the init", 'let log = (init: RequestInit) => {}; log = bound; function api(path: string, init: RequestInit) { log(init); return fetch(path, init); } api("/x", {});'],
      ["a local URL helper returns a Request", 'function withBase(path: string): Request { return new Request(path, { signal }); } function api(path: string, init?: RequestInit) { return fetch(withBase(path), init); } api("/x");'],
    ] as const).map(([name, code]) => ({ name: `may receive a signal: ${name}`, code })),
    ...([
      ["the body is read before the clear", "const res = await fetch(url, { signal: c.signal }); const data = await res.json(); clearTimeout(t); return data;"],
      ["the body is read inside the try", "try { const res = await fetch(url, { signal: c.signal }); return await res.json(); } finally { clearTimeout(t); }"],
      ["a helper bounds the read", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await withDeadline(res.json(), 30_000);"],
      ["a race bounds the read", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await Promise.race([res.json(), timeout]);"],
      ["the body is never read", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return res.ok;"],
      ["the body is streamed", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); if (!res.ok) throw new Error(await res.text()); return new Response(res.body);"],
      ["the response is an event stream", 'const res = await fetch(url, { headers: { accept: "text/event-stream" }, signal: c.signal }); clearTimeout(t); return res;'],
      ["the clear is conditional", "const res = await fetch(url, { signal: c.signal }); if (!res.ok) { clearTimeout(t); return null; } return await res.json();"],
      ["the clear belongs to a callback", "const res = await fetch(url, { signal: c.signal }); onClose(() => { clearTimeout(t); }); return await res.json();"],
      ["only a failure clears", "try { const res = await fetch(url, { signal: c.signal }); return res; } catch (error) { clearTimeout(t); throw error; }"],
      ["the clear is for an earlier fetch", "clearTimeout(t); const res = await fetch(url, { signal: c.signal }); return await res.json();"],
      ["another function runs the timer", "const res = await fetch(url, { signal: c.signal }); release(t); return await res.json();"],
      ["the response is not awaited", "const res = fetch(url, { signal: c.signal }); clearTimeout(t); return res;"],
      ["another abort remains", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await res.json();", "const c = new AbortController(); const t = setTimeout(() => c.abort(), 5000); onCancel(() => c.abort());"],
      ["the signal is combined", "const res = await fetch(url, { signal: AbortSignal.any([c.signal, AbortSignal.timeout(9000)]) }); clearTimeout(t); return await res.json();"],
      ["another object owns the signal", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await res.json();", "const c = createOwner(); const t = setTimeout(() => c.abort(), 5000);"],
      ["another class owns the signal", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await res.json();", "const c = new Owner(); const t = setTimeout(() => c.abort(), 5000);"],
      ["the timer does something else", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await res.json();", "const c = new AbortController(); const t = setTimeout(() => log(c.reason), 5000);"],
      ["another function schedules the abort", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await res.json();", "const c = new AbortController(); const t = onCancel(() => c.abort(), 5000);"],
      ["setTimeout is local", "const setTimeout = onCancel; const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await res.json();"],
      ["the signal is a member of another field", "const res = await fetch(url, { signal: c.other }); clearTimeout(t); return await res.json();"],
      ["a function reads the response", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); if (!res.ok) throw new Error(await res.text()); return readEvents(res);"],
      ["a class reads the response", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); if (!res.ok) throw new Error(await res.text()); return new Reader(res);"],
      ["an object holds the response", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); if (!res.ok) throw new Error(await res.text()); return { json: res };"],
      ["the body is destructured", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); if (!res.ok) throw new Error(await res.text()); const { body } = res; await body?.pipeTo(sink);"],
      ["the connection is upgraded", 'const res = await fetch(url, { headers: { Upgrade: "websocket" }, signal: c.signal }); clearTimeout(t); return res;'],
      ["the response may be an event stream", 'try { const res = await fetch(url, { signal: c.signal }); if (res.headers.get("content-type") === "text/event-stream") return res; return await res.text(); } finally { clearTimeout(t); }'],
      ["a later fetch replaces the response", "let res = await fetch(url, { signal: c.signal }); clearTimeout(t); if (!res.ok) res = await fetch(url, { signal: AbortSignal.timeout(5000) }); return await res.json();"],
      ["a callback reads the body inside the try", "try { return await retry(async () => { const res = await fetch(url, { signal: c.signal }); return res; }); } finally { clearTimeout(t); }"],
      ["finally does something else", "const res = await fetch(url, { signal: c.signal }).finally(() => done()); return await res.json();"],
      ["finally follows the read", "return await fetch(url, { signal: c.signal }).then((res) => res.json()).finally(() => clearTimeout(t));"],
      ["only a failed fetch clears", "const res = await fetch(url, { signal: c.signal }).catch(() => clearTimeout(t)); return await res.json();"],
      ["finally clears and the body is not read", "const res = await fetch(url, { signal: c.signal }).finally(() => clearTimeout(t)); return res.ok;"],
      ["another object clears", "const res = await fetch(url, { signal: c.signal }); clock.clearTimeout(t); return await res.json();"],
      ["another object schedules the abort", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await res.json();", "const c = new AbortController(); const t = clock.setTimeout(() => c.abort(), 5000);"],
      ["another window method gets the timer", "const res = await fetch(url, { signal: c.signal }); window.release(t); return await res.json();"],
      ["finally does something else and the body is read before the clear", "const res = await fetch(url, { signal: c.signal }).finally(() => done()); const data = await res.json(); clearTimeout(t); return data;"],
      ["the response is returned before the clear", "const res = await fetch(url, { signal: c.signal }); if (res.ok) return res; clearTimeout(t); return null;"],
      ["the response is returned before the clear inside a try", "try { const res = await fetch(url, { signal: c.signal }); if (res.ok) return res; clearTimeout(t); return null; } catch { return null; }"],
      ["a spread may replace the signal", "const res = await fetch(url, { signal: c.signal, ...options }); clearTimeout(t); return await res.json();"],
    ] as const).map(([name, body, setup]) => ({ name: `keeps a header deadline when ${name}`, code: withHeaderDeadline(body, setup) })),
    { name: "a spread without a signal keeps the signal", code: 'const extra = { method: "POST" }; fetch("/x", { signal, ...extra });' },
    {
      name: "accepts shadowed undefined",
      code: "function send(undefined: AbortSignal) { fetch('/x', {signal: undefined}); }",
    },
    {
      name: "accepts a later signal override",
      code: "fetch('/x', {signal: null, ...options});",
    },
    {
      name: "accepts a later explicit signal",
      code: "fetch('/x', {signal: null, signal: controller.signal});",
    },
    {
      name: "ignores an unknown computed override",
      code: "fetch('/x', {signal: null, [key]: value});",
    },
    {
      name: "ignores a signal getter",
      code: "fetch('/x', {get signal() { return null; }});",
    },
    {
      name: "abstains when an accessor can attach a signal during conversion",
      code: "const init = ({get headers() { this.signal = controller.signal; return {}; }} as RequestInit); fetch('/x', init);",
    },
    {
      name: "abstains when an accessor can replace a later null signal",
      code: "const init = {get headers() { this.signal = controller.signal; return {}; }, signal: null}; fetch('/x', init);",
    },
    {
      name: "abstains when an accessor can replace an earlier null signal",
      code: "const init = {signal: null, get headers() { this.signal = controller.signal; return {}; }}; fetch('/x', init);",
    },
    {
      name: "does not infer a forwarded Request reset through an accessor",
      code: "fetch(new Request('/x'), {get headers() { this.signal = controller.signal; return {}; }, signal: null});",
    },
    {
      name: "does not infer a later null reset through an inherited accessor",
      code: "fetch('/x', {__proto__: {get headers() { this.signal = controller.signal; return {}; }}, signal: null});",
    },
    {
      name: "does not infer an earlier null reset through an inherited accessor",
      code: "fetch('/x', {signal: null, __proto__: {get headers() { this.signal = controller.signal; return {}; }}});",
    },
    {
      name: "abstains on an unproved prototype that can supply an accessor",
      code: "fetch('/x', {signal: null, __proto__: optionsPrototype});",
    },
    {
      name: "preserves an undefined Request signal override",
      code: "fetch(new Request('/x'), {signal: undefined});",
    },
    {
      name: "preserves a Request signal after unknown spread",
      code: "fetch(new Request('/x'), {signal: null, ...options});",
    },
    {
      name: "preserves a wrapped valid signal",
      code: "fetch('/x', ({signal: controller.signal} satisfies RequestInit));",
    },
    {
      name: "preserves shadowed computed globals",
      code: "function send(globalThis) { globalThis['fetch']('/x'); }",
    },
    {
      name: "preserves a literal prototype signal",
      code: "fetch('/x', {__proto__: {signal: controller.signal}});",
    },
    {
      name: "abstains when a prototype write can supply an inherited signal",
      code: "const init = {} as RequestInit & { __proto__: RequestInit }; init.__proto__ = {signal: controller.signal}; fetch('/x', init);",
    },
    {
      name: "ignores a local init acquiring a signal",
      code: "const init = {signal: null}; init.signal = controller.signal; fetch('/x', init);",
    },
    {
      name: "ignores void with side effects",
      code: "fetch('/x', {signal: void configure()});",
    },

    {
      name: "preserves a Request signal with an inline init",
      code: "fetch(new Request('/items', {signal: AbortSignal.timeout(5000)}), {method: 'POST'});",
    },
    {
      name: "preserves a forwarded Request signal with a local init",
      code: "const request = new Request('/items', {signal: controller.signal}); const init = {method: 'POST'}; fetch(request, init);",
    },
    {
      name: "preserves an asserted forwarded Request signal",
      code: "fetch((new Request('/x', {signal: controller.signal}) as Request), {});",
    },
    {
      name: "preserves a satisfies wrapped forwarded Request signal",
      code: "fetch((new Request('/x', {signal: controller.signal}) satisfies Request), {});",
    },
    {
      name: "preserves an asserted const Request initializer and argument",
      code: "const request = new Request('/x', {signal: controller.signal}) as Request; fetch((request as Request), {});",
    },
    {
      name: "preserves a forwarded Request through an erased constructor wrapper",
      code: "fetch(new (Request as typeof Request)('/x', {signal: controller.signal}), {});",
    },
    {
      name: "accepts the documented bounded fetch",
      code: REQUIRE_FETCH_TIMEOUT_DOCUMENTATION.examples[0].files[0].source,
    },
    {
      name: "ignores codemod fixtures",
      code: "async function f() { await fetch('https://api.example.com/x'); }",
      filename:
        "/repo/src/v5/remove-overloads/__testfixtures__/bug-reports.input.tsx",
    },
    {
      name: "accepts AbortSignal.timeout (distinct filename: Oxlint's RuleTester rejects duplicate code)",
      filename: "src/timeout.ts",
      code: "await fetch(url, { signal: AbortSignal.timeout(5000) });",
    },
    {
      name: "accepts an AbortController signal",
      code: "await fetch(url, { method: 'POST', signal: controller.signal });",
    },
    {
      name: "accepts a quoted signal key",
      code: "await fetch(url, { 'signal': controller.signal });",
    },
    {
      name: "assumes a spread init may contain a signal",
      code: "await fetch(url, { ...init });",
    },
    {
      name: "assumes a computed init key may be signal",
      code: "await fetch(url, { [key]: value });",
    },
    {
      name: "assumes an identifier init may contain a signal",
      code: "await fetch(url, init);",
    },
    {
      name: "assumes an aliased const object may acquire a signal",
      code: "const init = { method: 'POST' }; const alias = init; await fetch(url, init);",
    },
    {
      name: "assumes a call result init may contain a signal",
      code: "await fetch(url, buildInit());",
    },
    {
      name: "assumes a conditional init may contain a signal",
      code: "await fetch(url, retry ? retryInit : initialInit);",
    },
    {
      name: "allows forwarding a Request",
      code: "await fetch(request);",
    },
    {
      name: "allows forwarding a cloned Request",
      code: "const proxy = (c) => fetch(c.req.raw.clone());",
    },
    {
      name: "allows forwarding a constructed Request",
      code: "await fetch(new Request(url));",
    },
    {
      name: "allows forwarding an object from a locally shadowed URL constructor",
      code: "function proxy(URL) { return fetch(new URL('/x')); }",
    },
    {
      name: "accepts an inline URL object with a signal",
      code: "await fetch(new URL('/v1/items', base), { signal: AbortSignal.timeout(5000) });",
    },
    {
      name: "ignores a service binding fetch",
      code: "await env.MY_SERVICE.fetch(request);",
    },
    {
      name: "ignores a custom client fetch",
      code: "await client.fetch(url);",
    },
    {
      name: "ignores a fetch parameter",
      code: "async function proxy(fetch: typeof globalThis.fetch) { await fetch('/x'); }",
    },
    {
      name: "ignores an imported fetch",
      code: "import fetch from 'node-fetch'; await fetch('/x');",
    },
    {
      name: "ignores a local fetch variable",
      code: "const fetch = makeClient(); await fetch('/x');",
    },
    {
      name: "ignores a shadowed explicit global receiver",
      code: "function request(globalThis) { return globalThis.fetch('/x'); }",
    },
    {
      name: "ignores test files",
      code: "await fetch('/x');",
      filename: "/repo/src/lib/api.test.ts",
    },
    {
      name: "ignores test directories",
      code: "await fetch('/x');",
      filename: "/repo/src/__tests__/helpers.ts",
    },
    {
      name: "ignores script directories",
      code: "await fetch('/x');",
      filename: "/repo/scripts/backfill.ts",
    },
    {
      name: "ignores mjs tooling",
      code: "await fetch('/x');",
      filename: "/repo/tools/one-off.mjs",
    },
    {
      name: "allows a configured wrapper module",
      code: "await fetch('/x');",
      options: [{ allowIn: ["**/http-client.ts"] }],
      filename: "/repo/src/lib/http-client.ts",
    },
    {"name": "accepts a signal in a Node-importing script", "code": "import { readFile } from \"node:fs/promises\";\nawait fetch(url, { signal: AbortSignal.timeout(1500) });", "filename": "/repo/scripts/smoke.mjs"},
    {"name": "ignores scripts with only a type import", "code": "import type { Stats } from \"node:fs\";\nawait fetch(\"/x\");", "filename": "/repo/scripts/seed.ts"},
    {"name": "ignores Bun scripts", "code": "#!/usr/bin/env bun\nawait fetch(\"/x\");", "filename": "/repo/scripts/smoke.mjs"},
    {"name": "ignores Deno scripts", "code": "#!/usr/bin/env deno\nawait fetch(\"/x\");", "filename": "/repo/scripts/poll.mts"},
    {"name": "allows unknown spreads in Node scripts", "code": "import process from \"node:process\";\nawait fetch(\"/x\", { ...options });", "filename": "/repo/scripts/poll.mts"},
    {"name": "allows opaque inits in Node scripts", "code": "import process from \"node:process\";\nawait fetch(\"/x\", options);", "filename": "/repo/scripts/poll.mts"},
    {"name": "allows forwarded Requests in Node scripts", "code": "import process from \"node:process\";\nawait fetch(new Request(\"/x\"));", "filename": "/repo/scripts/poll.mts"},
    {"name": "ignores Node script tests", "code": "import process from \"node:process\";\nawait fetch(\"/x\");", "filename": "/repo/scripts/poll.test.mts"},
    {"name": "honors allowIn for Node scripts", "code": "import process from \"node:process\";\nawait fetch(\"/x\");", "filename": "/repo/scripts/poll.mts", "options": [{"allowIn": ["**/scripts/poll.mts"]}]},
  ],
  invalid: [
    ...([
      ["template signal key", "fetch('/x', {[`signal`]: null});"],
      ["erased signal key", "fetch('/x', {['signal' as const]: null});"],
      ["scoped signal key", "const key='signal'; fetch('/x', {[key]: null});"],
      ["two-step signal key", "const first='signal'; const key=first; fetch('/x', {[key]: null});"],
      ["stable let signal key", "let key='signal'; fetch('/x', {[key]: null});"],
      ["local init with computed signal", "const key='signal'; const init={[key]: null}; fetch('/x', init);"],
      ["proven unrelated key without signal", "const key='headers'; fetch('/x', {[key]: headers});"],
      ["proven unrelated key after null", "const key='headers'; fetch('/x', {signal: null, [key]: headers});"],
      ["computed null after a literal signal", "fetch('/x', {signal: controller.signal, [`signal`]: null});"],
      ["literal null after a computed signal", "fetch('/x', {[`signal`]: controller.signal, signal: null});"],
      ["computed null after an unknown spread", "fetch('/x', {...options, [`signal`]: null});"],
      ["computed null resets a forwarded Request signal", "fetch(new Request('/x'), {[`signal`]: null});"],
      ["computed __proto__ is a data key", "fetch('/x', {['__proto__']: prototype, [`signal`]: null});"],
    ] as const).map(([name, code]) => ({ name, code, errors: [{ messageId: "missingSignal" as const }] })),
    { name: "destructured native fetch retains timeout requirement", code: "const { fetch: request } = globalThis; await request('https://api.example.com/items');", errors: [{ messageId: "missingSignal" }] },
    { name: "unrenamed window fetch is native", code: "const { fetch } = window; fetch('/items');", errors: [{ messageId: "missingSignal" }] },
    { name: "stable native fetch aliases preserve arguments", code: "const request = fetch; const send = request; send('/items');", errors: [{ messageId: "missingSignal" }] },
    { name: "stable member alias preserves arguments", code: "const request = globalThis.fetch; request('/items');", errors: [{ messageId: "missingSignal" }] },
    { name: "computed globalThis fetch is native", code: "await globalThis['fetch']('https://api.example.com/items');", errors: [{ messageId: "missingSignal" }] },
    { name: "computed window fetch is native", code: "window['fetch']('/items');", errors: [{ messageId: "missingSignal" }] },
    { name: "computed self fetch is native", code: "self[`fetch`]('/items');", errors: [{ messageId: "missingSignal" }] },
    { name: "parenthesized fetch preserves the native API", code: "await (fetch)('https://api.example.com/items');", errors: [{ messageId: "missingSignal" }] },

    ...([
      ["a URL helper with a literal path", 'fetch(withBase("/x"));'],
      ["a URL helper with a template", "fetch(withBase(`/x/${id}`));"],
      ["a URL helper with an absolute URL", 'fetch(proxyUrl("https://example.com/x"));'],
      ["a URL helper with an insecure URL", 'fetch(proxyUri("http://example.com/x"));'],
      ["a link helper", 'fetch(hrefFor("/x"));'],
      ["a URL helper on an object", 'fetch(routes.path("/x"));'],
      ["a URL helper and no init", 'fetch(withBase("/x"), undefined);'],
      ["String()", "fetch(String(target));"],
      ["toString()", "fetch(target.toString());"],
      ["href", "fetch(target.href);"],
      ["a concatenation", 'fetch(base + "/x");'],
      ["a local function that returns a string", "function target(id: number): string { return paths[id]; } fetch(target(1));"],
      ["a local const function that returns a string", "const target = (id: number): string => paths[id]; fetch(target(1));"],
      ["a const string", 'const target = "/x"; fetch(target);'],
      ["a const URL", 'const target = new URL("/x", base); fetch(target);'],
      ["a const built URL", 'const target = withBase("/x"); fetch(target);'],
      ["a string parameter", "function send(target: string) { return fetch(target); }"],
      ["a string parameter with a default", 'function send(target: string = "/x") { return fetch(target); }'],
      ["a string or URL parameter", "function send(target: string | URL) { return fetch(target); }"],
      ["a URL const", "const target: URL = build(); fetch(target);"],
      ["a camelCase helper with an acronym", 'fetch(buildURL("/x"));'],
      ["a snake_case helper", 'fetch(api_url("/x"));'],
      ["a helper named after the endpoint", 'fetch(endpointFor("/x"));'],
    ] as const).map(([name, code]) => ({ name: `checks a URL from ${name}`, code, errors: [{ messageId: "missingSignal" as const }] })),
    ...([
      ["by position", 'function api(path: string, init?: RequestInit) { return fetch(path, init); } api("/x", { method: "POST" }); api("/y");'],
      ["by spread", 'const api = async (path: string, init?: RequestInit) => fetch(path, { ...init, headers }); api("/x", { method: "POST" });'],
      ["to a built URL", 'function api(path: string, init?: RequestInit) { return fetch(withBase(path), init); } api("/x");'],
      ["to a URL from a local function", 'function withBase(path: string): string { return base + path; } function api(path: string, init?: RequestInit) { return fetch(withBase(path), init); } api("/x");'],
      ["to a fixed URL", 'function api(init?: RequestInit) { return fetch("/x", init); } api({ method: "POST" });'],
      ["from callers without a value", 'function api(path: string, init?: RequestInit) { return fetch(path, init); } api("/x", undefined);'],
      ["from a const init", 'function api(path: string, init?: RequestInit) { return fetch(path, init); } const init = { method: "POST" }; api("/x", init);'],
      ["after reading its fields", 'function headersOf(init?: RequestInit) { return new Headers(init?.headers); } function api(path: string, init?: RequestInit) { return fetch(path, { ...init, headers: headersOf(init) }); } api("/x");'],
      ["after setting another field", 'function api(path: string, init: RequestInit) { init.method = "POST"; return fetch(path, init); } api("/x", {});'],
      ["past a this parameter", 'function api(this: void, path: string, init?: RequestInit) { return fetch(path, init); } api("/x", { method: "POST" });'],
      ["through three functions", 'function a(path: string, init?: RequestInit) { return fetch(path, init); } function b(path: string, init?: RequestInit) { return a(path, { ...init }); } function c(path: string, init?: RequestInit) { return b(path, { ...init }); } c("/x");'],
      ["through two functions", 'function send(path: string, init?: RequestInit) { return fetch(path, init); } function api(path: string, init?: RequestInit) { return send(path, init); } api("/x");'],
      ["and retries itself", 'function api(path: string, init?: RequestInit) { return fetch(path, init).catch(() => api(path, { ...init, cache: "reload" })); } api("/x");'],
    ] as const).map(([name, code]) => ({ name: `checks an init forwarded ${name}`, code, errors: [{ messageId: "missingSignal" as const }] })),
    { name: "a spread of a null signal removes the deadline", code: "const reset = { signal: null }; fetch('/x', { signal: controller.signal, ...reset });", errors: [{ messageId: "missingSignal" }] },
    ...([
      ["cleared before the read is parsed", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return parse(await res.json());"],
      ["cleared after the headers", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await res.json();"],
      ["cleared in a finally before the read", "let res: Response; try { res = await fetch(url, { signal: c.signal }); } finally { clearTimeout(t); } if (!res.ok) throw new Error(await res.text());"],
      ["cleared while the response is returned", "try { return await fetch(url, { signal: c.signal }); } finally { clearTimeout(t); }"],
      ["cleared while a named response is returned", "try { const res = await fetch(url, { signal: c.signal }); return res; } finally { clearTimeout(t); }"],
      ["cleared before the response is returned", "const res = (await fetch(url, { signal: c.signal })) as Response; clearTimeout(t); return res;"],
      ["cleared while a pending response is returned", "try { return fetch(url, { signal: c.signal }); } finally { clearTimeout(t); }"],
      ["cleared when the fetch settles", "const res = await fetch(url, { signal: c.signal }).finally(() => clearTimeout(t)); return await res.json();"],
      ["followed by another field", 'const res = await fetch(url, { signal: c.signal, method: "POST" }); clearTimeout(t); return await res.json();'],
      ["cleared in a block when the fetch settles", "return fetch(url, { signal: c.signal }).finally(() => { clearTimeout(t); });"],
      ["cleared after another finally", "const res = await fetch(url, { signal: c.signal }).finally(() => done()); clearTimeout(t); return await res.json();"],
      ["cleared on the window", "const res = await fetch(url, { signal: c.signal }); window.clearTimeout(t); return await res.json();", "const c = new AbortController(); const t = globalThis.setTimeout(() => c.abort(), 5000);"],
      ["cleared before the headers are read", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); log(res.status, res.statusText, res.headers, res.url, res.redirected); return res.ok ? await res.json() : null;"],
      ["of a callback with more statements", "const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await res.json();", "const c = new AbortController(); const t = setTimeout(() => { late = true; c.abort(); }, 5000);"],
    ] as const).map(([name, body, setup]) => ({ name: `checks a deadline ${name}`, code: withHeaderDeadline(body, setup), errors: [{ messageId: "deadlineEndsEarly" as const }] })),
    ...["arrayBuffer", "blob", "bytes", "formData"].map((read) => ({
      name: `checks a deadline cleared before ${read}()`,
      code: withHeaderDeadline(`const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await res.${read}();`),
      errors: [{ messageId: "deadlineEndsEarly" as const }],
    })),
    {
      name: "checks a deadline beside a function that streams",
      code: `${withHeaderDeadline("const res = await fetch(url, { signal: c.signal }); clearTimeout(t); return await res.json();")} function stream() {}`,
      errors: [{ messageId: "deadlineEndsEarly" }],
    },
    {
      name: "checks computed global fetch",
      code: "globalThis['fetch']('/x');",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "checks an erased init assertion",
      code: "fetch('/x', ({} as RequestInit));",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "checks an erased null assertion",
      code: "fetch('/x', {signal: (null as AbortSignal | null)});",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "checks an immutable wrapped init",
      code: "const init = ({signal: null} satisfies RequestInit); fetch('/x', init);",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "checks an explicit absent init",
      code: "fetch('/x', undefined);",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "checks an explicit null init",
      code: "fetch('/x', null);",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects resetting a Request signal",
      code: "fetch(new Request('/x'), {signal: null});",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects resetting a wrapped forwarded Request signal",
      code: "fetch((new Request('/x', {signal: controller.signal}) as Request), {signal: null});",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "does not infer inherited cancellation from a shadowed Request",
      code: "function send(Request: Factory) { fetch(new (Request as Factory)('/x'), {}); }",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects resetting an aliased Request signal",
      code: "const request = new Request('/x', {signal: controller.signal}); const init = {signal: null}; fetch(request, init);",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects an own null overriding a prototype signal",
      code: "fetch('/x', {signal: null, __proto__: {signal: controller.signal}});",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects null signal",
      code: "fetch('/x', {'signal': null});",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects undefined signal",
      code: "fetch('/x', {'signal': undefined});",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects void zero signal",
      code: "fetch('/x', {'signal': void 0});",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects null after a spread",
      code: "fetch('/x', {...options, signal: null});",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects a final null override",
      code: "fetch('/x', {signal: controller.signal, signal: null});",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects a computed literal null signal",
      code: "fetch('/x', {['signal']: null});",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects an immutable local null signal",
      code: "const init = {signal: null}; fetch('/x', init);",
      errors: [{ messageId: "missingSignal" }],
    },

    {
      name: "reports the documented unbounded fetch",
      code: REQUIRE_FETCH_TIMEOUT_DOCUMENTATION.examples[1].files[0].source,
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects a production fetch without a signal",
      code: "async function f() { await fetch('https://api.example.com/x'); }",
      filename: "/repo/src/clients/api-client.ts",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects an inline relative URL without an init",
      code: "await fetch('/api/things');",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects an inline absolute URL without an init",
      code: "const res = await fetch('https://api.example.com/v1/things');",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects a template literal URL without an init",
      code: "await fetch(`/api/items/${id}`);",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects an inline URL object without an init",
      code: "await fetch(new URL('/v1/items', base));",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects an object init without a signal",
      code: "await fetch(url, { method: 'POST', body });",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects an empty object init",
      code: "await fetch(url, {});",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects a static const init whose only mutation cannot add a signal",
      code: "const init: RequestInit = { method: 'POST' }; init.body = body; await fetch(url, init);",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects globalThis.fetch without a signal",
      code: "await globalThis.fetch('/api/things');",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects window.fetch without a signal",
      code: "await window.fetch(url, { method: 'POST' });",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "rejects self.fetch without a signal",
      code: "await self.fetch('/api/things');",
      errors: [{ messageId: "missingSignal" }],
    },
    {
      name: "does not exempt a file outside allowIn",
      code: "await fetch('/x');",
      options: [{ allowIn: ["**/http-client.ts"] }],
      filename: "/repo/src/routes/page.ts",
      errors: [{ messageId: "missingSignal" }],
    },
    {"name": "reports an unbounded fetch in a Node-importing script", "code": "import process from \"node:process\";\nawait fetch(`https://api.example.com/repos/${process.env.REPO}/comments`, { method: \"POST\", body: \"{}\" });", "filename": "/repo/.github/scripts/comment-preview.mts", "errors": [{"messageId": "missingSignal"}]},
    {"name": "reports an unbounded fetch in a Node-shebang script", "code": "#!/usr/bin/env node\nawait fetch(\"https://api.example.com/marker\", { method: \"POST\" });", "filename": "/repo/.github/scripts/record-baseline.mjs", "errors": [{"messageId": "missingSignal"}]},
  ],
});

const fetchImports = [{ module: "@example/http", export: "request" }];
const configured = [{ fetchImports }];
const clientImport = 'import { request } from "@example/http";';
const missingClientSignal = [{ messageId: "missingClientSignal" as const }];

RULE_TESTER.run("require-fetch-timeout configured imports", rule, {
  valid: [
    { name: "requires opt-in", code: `${clientImport} request("/items");` },
    { name: "ignores the same name from another module", code: 'import { request } from "@example/cache"; request("/items");', options: configured },
    { name: "ignores a different export from the configured module", code: 'import { cached as request } from "@example/http"; request("/items");', options: configured },
    { name: "ignores a shadowed import", code: `${clientImport} function load(request: Client) { request("/items"); }`, options: configured },
    { name: "ignores a shadowed namespace", code: 'import * as http from "@example/http"; function load(http: Client) { http.request("/items"); }', options: configured },
    { name: "distinguishes quoted exports from namespace imports", code: 'import { "*" as facade } from "@example/http"; facade.request("/items");', options: configured },
    { name: "ignores a default object's property", code: 'import http from "@example/http"; http.request("/items");', options: configured },
    { name: "ignores a type-only import", code: 'import { type request } from "@example/http"; request("/items");', options: configured },
    { name: "accepts an owner signal", code: `${clientImport} request("/items", { signal: controller.signal });`, options: configured },
    { name: "leaves dynamic signals alone", code: `${clientImport} request("/items", { signal: signal ?? null });`, options: configured },
    { name: "leaves unknown spreads alone", code: `${clientImport} request("/items", { signal: null, ...init });`, options: configured },
    { name: "leaves spread arguments alone", code: `${clientImport} request("/items", ...options);`, options: configured },
    { name: "leaves forwarded Request objects alone", code: `${clientImport} request(new Request("/items"), {});`, options: configured },
    { name: "leaves a lone ambiguous input alone", code: `${clientImport} function load(input: RequestInfo) { request(input); }`, options: configured },
    { name: "leaves a lone URL from an opaque helper alone", code: `${clientImport} import { build } from "./build"; request(build("42"));`, options: configured },
    { name: "leaves an opaque init alone", code: `${clientImport} import { build } from "./build"; request(build("42"), options);`, options: configured },
    { name: "leaves a configured client's response lifetime to the client", code: `${clientImport} ${withHeaderDeadline('const res = await request("/items", { signal: c.signal }); clearTimeout(t); return await res.json();')}`, options: configured },
    { name: "leaves a helper's init alone when one caller passes a signal", code: `${clientImport} async function send(path: string, init: RequestInit) { return request(path, init); } send("/a", { method: "PUT" }); send("/b", { signal: c.signal });`, options: configured },
    { name: "leaves an exported helper's init alone", code: `${clientImport} export async function send(path: string, init: RequestInit) { return request(path, init); } send("/a", { method: "PUT" });`, options: configured },
    { name: "leaves a helper that hands its init to another import alone", code: `${clientImport} import { withDeadline } from "./deadline"; async function send(path: string, init: RequestInit) { withDeadline(init); return request(path, init); } send("/a", { method: "PUT" });`, options: configured },
    { name: "leaves a helper that adds the signal after the spread alone", code: `${clientImport} async function send(path: string, init: RequestInit) { return request(path, { ...init, signal: AbortSignal.timeout(5000) }); } send("/a", { method: "PUT" });`, options: configured },
    { name: "honors wrapper path exemptions with imports enabled", code: `${clientImport} request("/items");`, filename: "/repo/src/cached-client.ts", options: [{ fetchImports, allowIn: ["**/cached-client.ts"] }] },
  ],
  invalid: [
    { name: "flags omitted init on an aliased named import", code: 'import { request as send } from "@example/http"; send("/items");', options: configured, errors: missingClientSignal },
    { name: "flags an explicitly configured quoted export", code: 'import { "*" as send } from "@example/http"; send("/items");', options: [{ fetchImports: [{ module: "@example/http", export: "*" }] }], errors: missingClientSignal },
    { name: "flags an empty namespace call init", code: 'import * as http from "@example/http"; http["request"]("/items", {});', options: configured, errors: missingClientSignal },
    { name: "flags an explicit empty init on a configured default import", code: 'import send from "@example/other-http"; send("/items", void 0);', options: [{ fetchImports: [...fetchImports, { module: "@example/other-http", export: "default" }] }], errors: missingClientSignal },
    { name: "flags literal null on a string input", code: `${clientImport} function load(path: string) { request(path, { signal: null }); }`, options: configured, errors: missingClientSignal },
    { name: "flags an init without a signal when a helper builds the URL", code: `${clientImport} import { itemPath } from "./paths"; request(itemPath("42"), { method: "DELETE" });`, options: configured, errors: missingClientSignal },
    { name: "flags an immutable init with an empty signal", code: `${clientImport} const init = { signal: undefined }; request("/items", init);`, options: configured, errors: missingClientSignal },
    { name: "follows an init through private helpers that no caller bounds", code: `${clientImport} async function send(path: string, init: RequestInit) { return request(path, init); } async function sendTwice(path: string, init: RequestInit) { await send(path, init); return send(path, init); } export async function save(id: string) { return sendTwice(itemPath(id), { method: "PUT" }); }`, options: configured, errors: missingClientSignal },
    { name: "follows an init through a namespace client", code: 'import * as http from "@example/http"; async function send(path: string, init: RequestInit) { return http.request(path, init); } send("/a", { method: "PUT" });', options: configured, errors: missingClientSignal },
    { name: "follows an init that a private helper spreads", code: `${clientImport} async function send(path: string, init: RequestInit) { return request(path, { ...init, method: "PUT" }); } send("/a", { body });`, options: configured, errors: missingClientSignal },
    { name: "continues to report unbounded native fetch", code: 'fetch("/items");', options: configured, errors: [{ messageId: "missingSignal" }] },
  ],
});

it("distinguishes Request signal reset from signal inheritance", () => {
  const controller = new AbortController();
  const initial = new Request("https://example.com", {
    signal: controller.signal,
  });
  const reset = new Request(initial, { signal: null });
  const inherited = new Request(initial, { signal: undefined });
  controller.abort();
  expect(initial.signal.aborted).toBe(true);
  expect(reset.signal.aborted).toBe(false);
  expect(inherited.signal.aborted).toBe(true);
});

it("inherits cancellation from a RequestInit prototype assigned before use", () => {
  const controller = new AbortController();
  const init: RequestInit = {};
  expect(Reflect.set(init, "__proto__", { signal: controller.signal })).toBe(
    true,
  );
  const request = new Request("https://example.com", init);
  controller.abort();
  expect(request.signal.aborted).toBe(true);
});

it("reads RequestInit accessor effects before the signal regardless of declaration order", () => {
  const controller = new AbortController();
  const options: readonly RequestInit[] = [
    {
      get headers() {
        this.signal = controller.signal;
        return {};
      },
      signal: null,
    },
    {
      signal: null,
      get headers() {
        this.signal = controller.signal;
        return {};
      },
    },
  ];
  const requests = options.map(
    (init) => new Request("https://example.com", init),
  );
  controller.abort();
  for (const request of requests) expect(request.signal.aborted).toBe(true);
});

it("reads inherited RequestInit accessor effects before an own null signal", () => {
  const controller = new AbortController();
  const init: RequestInit = { signal: null };
  expect(
    Reflect.setPrototypeOf(init, {
      get headers() {
        Reflect.set(this, "signal", controller.signal);
        return {};
      },
    }),
  ).toBe(true);
  const request = new Request("https://example.com", init);
  controller.abort();
  expect(request.signal.aborted).toBe(true);
});

it("preserves or resets a forwarded native Request signal through computed keys", () => {
  const controller = new AbortController();
  const request = new Request("https://example.com", { signal: controller.signal });
  const inherited = new Request(request, { ["signal"]: undefined });
  const reset = new Request(request, { [`signal`]: null });
  controller.abort();
  expect(inherited.signal.aborted).toBe(true);
  expect(reset.signal.aborted).toBe(false);
});
