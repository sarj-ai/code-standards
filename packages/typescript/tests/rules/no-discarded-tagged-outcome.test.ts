// vitest: shared-module-graph
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-discarded-tagged-outcome.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-discarded-tagged-outcome", rule, {
  valid: [
  "type Outcome = { ok: true } | { ok: false }; function save(): Outcome { return { ok: true }; } eval('save = () => undefined'); save();",
  "type Outcome = { ok: true } | { ok: false }; function save(): Outcome { return { ok: true }; } Function('globalThis.save = () => undefined')(); save();",

  "type Outcome = { ok: true; value: string } | { ok: false; error: string }; function save(): Outcome { return { ok: true, value: 'saved' }; } const result = save(); if (!result.ok) report(result.error);",
  "type Outcome = { ok: true; value: string } | { ok: false; error: string }; function save(): Outcome { return { ok: true, value: 'saved' }; } function run() { return save(); }",
  "function save(): void { sideEffect(); } save();",
  "type Event = { kind: 'keyboard'; key: string } | { kind: 'mouse'; x: number }; function dispatch(): Event { return { kind: 'mouse', x: 1 }; } dispatch();",
  "import { save } from \"./external.js\"; save();",
  "function save() { return { ok: true }; } save();",
  "type Outcome = { ok: true; value: string } | { ok: false; error: string }; function save(): Outcome { return { ok: true, value: 'saved' }; } function run(save: () => void) { save(); }",
  "type Outcome = { ok: true } | { ok: false } | undefined; function save(): Outcome {} save();",
  "type Outcome = { ok: true } | { ok: false }; async function save(): Promise<Outcome> { return { ok: true }; } save();",
  "type Outcome = { ok: true } | { ok: false }; function save(): void; function save(): Outcome { return { ok: true }; } save();",
  "type Outcome = { ok: true; then(resolve: (value: string) => void): void } | { ok: false; then(resolve: (value: string) => void): void }; function save(): Outcome { return { ok: false, then(resolve) { resolve('handled'); } }; } async function run() { await save(); }"
],
  invalid: [
  {
    "code": "type Outcome = { ok: true; value: string } | { ok: false; error: string }; function save(): Outcome { return { ok: true, value: 'saved' }; } save();",
    "errors": [
      {
        "messageId": "noDiscardedTaggedOutcome"
      }
    ]
  },
  {
    "code": "type Outcome = { ok: true; value: string } | { ok: false; error: string }; function save(): Outcome { return { ok: true, value: 'saved' }; } void save();",
    "errors": [
      {
        "messageId": "noDiscardedTaggedOutcome"
      }
    ]
  },
  {
    "code": "type Outcome = { ok: true } | { ok: false }; const save = (): Outcome => ({ ok: true }); save();",
    "errors": [
      {
        "messageId": "noDiscardedTaggedOutcome"
      }
    ]
  },
  {
    "code": "interface Accepted { kind: 'accepted'; value: string } interface Rejected { kind: 'rejected'; reason: string } type Outcome = Accepted | Rejected; function save(): Outcome { return { kind: 'accepted', value: 'x' }; } save();",
    "errors": [
      {
        "messageId": "noDiscardedTaggedOutcome"
      }
    ]
  },
  {
    "code": "type Outcome = { ok: true } | { ok: false }; async function save(): Promise<Outcome> { return { ok: true }; } async function run() { await save(); }",
    "errors": [
      {
        "messageId": "noDiscardedTaggedOutcome"
      }
    ]
  }
],
});

const discarded = (code: string) => ({ code, errors: [{ messageId: "discardedResponse" }] });

ruleTester().run("no-discarded-tagged-outcome: discarded Response", rule, {
  valid: [
    "await fetch(url);",
    "await fetch(url, { method: 'GET' });",
    "await fetch(url, { method: 'head' });",
    "await fetch(url, { method });",
    "await fetch(url, init);",
    "await fetch(url, { ...init });",
    "await fetch(url, { method: 'POST', ...init });",
    "await fetch(url, { method: 'POST', [key]: value });",
    "await fetch(url, { method: editing ? 'PUT' : 'GET' });",
    "const init = { method: 'POST' }; init.method = 'GET'; await fetch(url, init);",
    "let method = 'POST'; method = 'GET'; await fetch(url, { method });",
    "fetch(url, { method: 'GET' }).then(() => refresh());",
    "await fetch(url, { method: 'POST', keepalive: true });",
    "fetch(url, { method: 'POST', keepalive: true }).then(() => refresh());",
    "fetch(url, { method: 'POST' });",
    "void fetch(url, { method: 'POST' });",
    "fetch(url, { method: 'POST' }).catch(report);",
    "await fetch(url, { method: 'POST' }).catch(() => {});",
    "await fetch(url, { method: 'POST' }).catch(() => { /* best effort */ });",
    "await fetch(url, { method: 'POST' }).catch(() => false);",
    "await fetch(url, { method: 'POST' }).catch(() => { return false; });",
    "await fetch(url, { method: 'POST' }).catch(noop);",
    "await fetch(url, { method: 'POST' }).catch(_.noop);",
    "await fetch(url).catch(report);",
    "await fetch(url, { keepalive: true, method: 'POST' }).catch(report);",
    "await save(url, { method: 'POST' }).catch(report);",
    "const response = await fetch(url, { method: 'POST' }).catch(report);",
    "try { await fetch(url, { method: 'POST' }).catch(report); } catch {}",
    "await fetch(url, { method: 'POST' }).catch(report).then(() => refresh());",
    "fetch(url, { method: 'POST' }).then(() => {});",
    "try { await fetch(url, { method: 'POST' }); } catch {}",
    "try { const id = read(); if (id) { await fetch(url, { method: 'POST' }); } } catch { /* best effort */ }",
    "fetch(url, { method: 'POST' }).then(() => undefined).catch(report);",
    "fetch(url, { method: 'POST' }).then(() => void 0);",
    "const init = { method: 'POST', keepalive: true }; await fetch(url, init);",
    "class Client { async save() { await this.fetch(url, { method: 'POST' }); } }",
    "try { await fetch(url, { method: 'POST' }); } catch { /* best effort */ } finally { done(); }",
    "import { fetch } from './http'; await fetch(url, { method: 'POST' });",
    "async function save(fetch) { await fetch(url, { method: 'POST' }); }",
    "async function save(fetcher: typeof fetch) { await fetcher(url, { method: 'POST' }); }",
    "await client.fetch(url, { method: 'POST' });",
    "await clients.get(id).fetch(url, { method: 'POST' });",
    "async function save(stub: Client) { await stub.fetch(url, { method: 'POST' }); }",
    "const response = await fetch(url, { method: 'POST' });",
    "const save = () => fetch(url, { method: 'POST' });",
    "async function save() { return await fetch(url, { method: 'POST' }); }",
    "check(await fetch(url, { method: 'POST' }));",
    "fetch(url, { method: 'POST' }).then((response) => check(response));",
    "function check(response) { assertOk(response); } fetch(url, { method: 'POST' }).then(check);",
    "import { check } from './http'; fetch(url, { method: 'POST' }).then(check);",
    "fetch(url, { method: 'POST' }).then(function () { check(arguments[0]); });",
    "fetch(url, { method: 'POST' }).then((response) => check(response)).then(() => refresh());",
    "async function send(path, init) { const response = await fetch(path, init); if (!response.ok) throw new Error('refused'); return response; } await send(url, { method: 'POST' });",
    "async function send(path, init) { const response = await fetch(path, init); return response.json(); } await send(url, { method: 'POST' });",
    "const send = (path, init) => fetch(path, init).then(check); await send(url, { method: 'POST' });",
    "import { send } from './http'; await send(url, { method: 'POST' });",
    "const send = (path, init) => fetch(path, init); await send(url);",
    "const send = (path, init) => fetch(path, init); await send(url, { method: 'GET' });",
    "const send = (path, init) => fetch(path, init); await send(...request);",
    "const send = (path, init) => fetch(path, { method: 'POST', ...init }); await send(url, { method: 'GET' });",
    "async function send(path, init) { await send(path, { ...init }); return fetch(path, init); }",
    "try { await fetch(url, { method: 'POST' }); reload(); } catch {}",
    "try { for (const url of urls) { await fetch(url, { method: 'POST' }); } } catch {}",
    "await fetch(url, { method: 'POST' }).then(() => undefined);",
    "const stub = ns.get(ns.idFromName(name)); await stub.fetch(url, { method: 'POST' });",
    "const id = ns.idFromString(name); await ns.get(id).fetch(url, { method: 'POST' });",
    "const stub = ns.getByName(name); await stub.fetch(url, { method: 'POST' });",
    "async function save(stub: DurableObjectStub) { await stub.fetch(url, { method: 'POST' }); }",
    "async function save(api: Fetcher) { await api.fetch(url, { method: 'POST' }); }",
    "await fetch(url, { method: 'POST', mode: 'no-cors' });",
    "await fetch(url, { method: 'POST' }).then(() => undefined, () => undefined);",
    "fetch(url, { method: 'POST' }).then(() => refresh()).catch(() => {});",
    "fetch(url, { method: 'POST' }).then(() => refresh()).then(() => close()).catch(() => undefined);",
    "fetch(url, { method: 'POST' }).then(() => refresh()).catch(noop);",
    "fetch(url, { method: 'POST' }).then(() => refresh()).catch(() => null);",
    "fetch(url, { method: 'POST' }).then(() => refresh()).catch(() => false);",
    "try { await fetch(url, { method: 'POST' }).then(() => refresh()); } catch {}",
    "try { await fetch(url, { method: 'POST' }).then(() => refresh()).finally(() => done()); } catch {}",
    "await fetch(url, { method: 'POST' }).catch(() => {}).finally(() => setBusy(false));",
    "await fetch(url, { method: 'POST' }).finally(() => setBusy(false)).catch(() => {});",
    "const results = await Promise.all(ids.map((id) => fetch(url + id, { method: 'POST' })));",
    "await Promise.all(ids.map((id) => fetch(url + id)));",
    "await Promise.all(ids.map(async (id) => { const r = await fetch(url + id, { method: 'POST' }); if (!r.ok) throw new Error('x'); return r; }));",
    "await Promise.all([fetch(url), fetch(other, { method: 'GET' })]);",
    "await Promise.all(ids.map((id) => fetch(url + id, { method: 'POST' }).catch(() => {})));",
    "async function run(Promise) { await Promise.all([fetch(url, { method: 'POST' })]); }",
    "try { await Promise.all(ids.map((id) => fetch(url + id, { method: 'POST' }))); } catch {}",
    "await Promise.allSettled(ids.map((id) => fetch(url + id, { method: 'POST' })));",
    "const send = (path, method?) => fetch(path, { method: 'POST', method }); await send(url);",
    "const settle = () => done(); fetch(url, { method: 'POST' }).then(settle, settle);",
    "fetch(url, { method: 'POST' }).then(() => null);",
    "fetch(url, { method: 'POST' }).then(() => { return; });",
    "const init = { method: 'POST' }; Object.assign(init, { keepalive: true }); await fetch(url, init);",
    "const init = { method: 'POST' }; prepare(init); await fetch(url, init);",
    "const send = (path, init) => { init.keepalive = true; return fetch(path, init); }; await send(url, { method: 'POST' });",
    "const send = (path, init) => { prepare(init); return fetch(path, init); }; await send(url, { method: 'POST' });",
    "const init = { method: 'POST' }; prepare(init as Init); await fetch(url, init);",
    "const init = { method: 'POST' }; const draft = init; draft.method = 'GET'; await fetch(url, init);",
    "const send = (path, init) => { init.method = 'GET'; return fetch(path, init); }; const init = { method: 'POST' }; await send(url, init); await fetch(url, init);",
    "const send = (path, mode) => fetch(path, { method: 'POST', mode }); await send(url, mode);",
    "const a = { ...a, method: 'POST', ...a }; await fetch(url, a);",
    { code: "await fetch(url, { method: 'POST' });", filename: "src/orders.test.ts" },
    { code: "await fetch(url, { method: 'POST' });", filename: "tools/e2e-orders.ts" },
  ],
  invalid: [
    ...["POST", "PUT", "PATCH", "DELETE", "delete"].map((method) => discarded(`await fetch(url, { method: "${method}" });`)),
    discarded("(await fetch(url, { method: 'POST' }));"),
    discarded("void await fetch(url, { method: 'POST' });"),
    discarded("(await fetch(url, { method: 'POST' })) as Response;"),
    discarded("await window.fetch(url, { method: 'POST' });"),
    discarded("const METHOD = 'POST'; await fetch(url, { method: METHOD });"),
    discarded("await fetch(url, { method: editing ? 'PUT' : 'POST' });"),
    discarded("await fetch(url, { ...init, method: 'POST' });"),
    discarded("const init = { method: 'POST' }; await fetch(url, init);"),
    discarded("await fetch(url, { method: 'POST', keepalive: false });"),
    discarded("try { await fetch(url, { method: 'POST' }); } catch { showError(); }"),
    discarded("await fetch(url, { method: 'POST' }).catch(report);"),
    discarded("await fetch(url, { method: 'DELETE' }).catch((error) => { console.warn(error); });"),
    discarded("import { report } from './report'; async function save() { await fetch(url, { method: 'PUT' }).catch(report); close(); }"),
    discarded("await fetch(url, { method: 'POST', mode: 'cors' });"),
    discarded("try { try { await fetch(url, { method: 'POST' }); } catch { showError(); } } catch {}"),
    discarded("try { run(async () => { await fetch(url, { method: 'POST' }); }); } catch {}"),
    discarded("try { load(); } catch {} finally { await fetch(url, { method: 'POST' }); }"),
    discarded("try { await fetch(url, { method: 'POST' }); } finally { done(); }"),
    discarded("fetch(url, { method: 'POST' }).then(() => refresh());"),
    discarded("await fetch(url, { method: 'POST' }).then(() => refresh());"),
    discarded("fetch(url, { method: 'POST' }).then(() => refresh()).then(() => close());"),
    discarded("fetch(url, { method: 'POST' }).then(function () { refresh(); });"),
    discarded("function refresh() { load(); } fetch(url, { method: 'POST' }).then(refresh);"),
    discarded("fetch(url, { method: 'POST' }).then(refresh); const refresh = () => load();"),
    discarded("fetch(url, { method: 'POST' }).then(() => refresh()).catch(report);"),
    discarded("fetch(url, { method: 'POST' }).then(() => refresh(), () => fail());"),
    discarded("async function save() { try { await fetch(url, { method: 'POST' }); } catch { return; } done(); }"),
    discarded("for (const url of urls) { try { await fetch(url, { method: 'POST' }); } catch { continue; } done(); }"),
    discarded("fetch(url, { method: 'POST' }).then(() => true).catch(() => false);"),
    discarded("fetch(url, { method: 'POST' }).then(() => close(), showError).catch(() => {});"),
    discarded("fetch(url, { method: 'POST' }).then(() => close()).then(next, showError).catch(() => {});"),
    discarded("const init = { method: 'POST' }; const send = (path, options) => fetch(path, options); await fetch(url, init); send(url, init);"),
    discarded("try { await fetch(url, { method: 'POST' }); } catch { return fail(); }"),
    discarded("const init = { method: 'POST' }; console.log(init.method); await fetch(url, init); const send = (path, options) => fetch(path, options); send(url, init);"),
    discarded("const save = () => fetch(url, { method: 'POST' }).then(() => refresh());"),
    discarded("const send = (path, init) => fetch(base + path, init); await send(url, { method: 'POST' });"),
    discarded("const send = (path, init) => fetch(base + path, init); send(url, { method: 'POST' }).then(() => refresh());"),
    discarded("async function send(path, init = {}) { const headers = auth(); return await fetch(path, { ...init, headers }); } await send(url, { method: 'PATCH' });"),
    discarded("const send = (path, body) => fetch(path, { method: 'POST', body }); await send(url, body);"),
    discarded("function send(path: string, body?: string) { return fetch(path, { method: 'POST', body }); } await send(url);"),
    discarded("function send(path: string, keepalive?: boolean) { return fetch(path, { method: 'POST', keepalive: true, keepalive }); } await send(url);"),
    discarded("await fetch(url, { method: 'POST' }).finally(() => setBusy(false));"),
    discarded("await fetch(url, { method: 'PATCH' }).catch(report).finally(() => setBusy(false));"),
    discarded("await fetch(url, { method: 'POST' }).finally(() => setBusy(false)).catch(report);"),
    discarded("await Promise.all(ids.map((id) => fetch(url + id, { method: 'POST' })));"),
    discarded("await Promise.all(ids.map((id) => { const target = url + id; return fetch(target, { method: 'POST' }); }));"),
    discarded("await Promise.all([fetch('/a', { method: 'POST' }), fetch('/b', { method: 'DELETE' })]);"),
    discarded("const send = (path, init) => fetch(path, { method: 'POST', ...init }); await send(url);"),
    discarded("const send = (method, path) => fetch(path, { method }); await send('DELETE', url);"),
    discarded("const send = (path, method = 'POST') => fetch(path, { method }); await send(url);"),
  ],
});

const root = mkdtempSync(join(tmpdir(), "no-discarded-tagged-outcome-"));
mkdirSync(join(root, "lib"));
const project = {
  "package.json": "{}",
  "tsconfig.json": `{ "compilerOptions": { "paths": { "@/*": ["./*"] } } }`,
  "lib/http.ts": `
    export async function request({ body, method = "GET", url }: Options): Promise<Result> {
      let response: Response;
      try {
        response = await fetch(url, { body: body === undefined ? undefined : JSON.stringify(body), method });
      } catch (error) {
        return { error: String(error), ok: false };
      }
      const raw: unknown = await response.json();
      if (!response.ok) return { error: codeOf(raw) ?? "http", ok: false };
      return { data: raw, ok: true };
    }
    function codeOf(raw: unknown): string | null { return typeof raw === "string" ? raw : null; }
    export async function requireOk(response: Response) { if (!response.ok) throw new Error("refused"); return response; }
  `,
  "lib/client.ts": `
    import { toast } from "sonner";
    import { request, requireOk } from "./http";
    const transport = globalThis.fetch.bind(globalThis);
    const postInit = (body: unknown) => ({ body: JSON.stringify(body), method: "POST" });
    async function requestJson(path: string, init: RequestInit) {
      try {
        const res = await fetch(path, { ...init, signal: AbortSignal.timeout(1000) });
        if (!res.ok) { console.warn(res.status); return null; }
        const parsed = Schema.safeParse(await res.json());
        return parsed.success ? parsed.data : null;
      } catch (error) { console.warn(error); return null; }
    }
    const send = (body: unknown) => transport("/api", postInit(body));
    const showError = (message: string) => toast.error(message);
    export async function remove(id: string) { const r = await request({ method: "DELETE", url: "/api/" + id }); return r.ok; }
    export async function save(body: unknown) { try { const r = await send(body); return r.ok; } catch { return false; } }
    export const rename = async (body: unknown) => requestJson("/api", postInit(body));
    export async function reset() { const r = await request({ method: "POST", url: "/api" }); return r.ok && isOk(r.data); }
    export async function disconnect() { return (await requestJson("/api", postInit({}))) !== null; }
    export const api = Object.freeze({ patch: async (id: string): Promise<Result> => request({ method: "PATCH", url: id }) });
    export async function untested(body: unknown) { try { const res = await fetch("/api", { method: "POST", body }); return await res.json(); } catch { return null; } }
    export async function put(path: string, method = "PUT") { const res = await fetch(path, { method }); return res.ok ? res.json() : null; }
    export async function optional(path: string, options: Options) { const res = await fetch(path, { keepalive: options.keepalive, method: options.method ?? "GET" }); return { ok: res.ok }; }

    export async function warm(path: string) { const r = await request({ url: path }); return r.ok; }
    export async function throwing(id: string) { const r = await requireOk(await fetch(id, { method: "DELETE" })); return r.status === 204 ? null : r.json(); }
    export async function rethrowing(body: unknown) { const r = await send(body); if (!r.ok) throw new Error("refused"); return true; }
    export async function told(body: unknown) { const ok = await save(body); if (!ok) reportFailure(); return ok; }
    export async function toldInside(body: unknown) { return told(body); }
    export async function toldShort(body: unknown) { const r = await send(body); if (!r.ok) showError(String(r.status)); return r.ok; }
    export async function toldByState(body: unknown) { const r = await send(body); store.failed = !r.ok; return r.ok; }
    export async function toldByCount(body: unknown) { const r = await send(body); if (!r.ok) store.failed++; return r.ok; }
    export async function toldByAssign(body: unknown) { const r = await send(body); if (!r.ok) Object.assign(store, { failed: true }); return r.ok; }
    export async function toldByNew(body: unknown) { const r = await send(body); if (!r.ok) new Notification("Not saved"); return r.ok; }
    export async function toldByReader(body: unknown) { const r = await send(body); const count = countOf(r); return r.ok; }
    const countOf = (response: Response) => store.count++;
    export async function timed(body: unknown) { try { const r = await send(body); const size = new Headers(r.headers); return r.ok; } catch { return false; } }
    export async function bodyVerdict(body: unknown) { try { const res = await send(body); const data = await res.json(); return { ok: data.ok === true }; } catch { return { ok: false }; } }
    export async function bySchema(body: unknown) { try { const res = await send(body); const parsed = Schema.safeParse(await res.json()); return { ok: parsed.success }; } catch { return { ok: false }; } }
    async function bodyOf(response: Response) { try { return await response.json(); } catch (error) { console.warn(error); return {}; } }
    async function reportedBody(response: Response) { try { return await response.json(); } catch (error) { report(error); return {}; } }
    async function noticedBody(response: Response, notice: Notice) { try { return await response.json(); } catch { notice.show("failed"); return {}; } }
    const notifier = { fail: (msg: string) => { toast.error(msg); return {}; } };
    const reporter = { get: (status: number) => { toast.error(String(status)); return {}; } };
    const ERRORS = ["bad", "denied"] as const;
    function errorOf(raw: unknown) { return ERRORS.find((entry) => entry === raw) ?? "http"; }
    async function notifyingBody(response: Response) { if (!response.ok) return notifier.fail(await response.text()); return await response.json(); }
    async function reporterGetBody(response: Response) { if (!response.ok) return reporter.get(response.status); return await response.json(); }
    async function callbackBody(response: Response, onFail: (r: Response) => Promise<void>) { if (!response.ok) { const _ = await onFail(response); return {}; } return await response.json(); }
    async function hooksBody(response: Response, hooks: { onError: (r: Response) => unknown }) { if (!response.ok) return hooks.onError(response); return await response.json(); }
    export async function toldByNotice(body: unknown, notice: Notice) { const r = await send(body); const data = await noticedBody(r, notice); return { ok: r.ok && data.ok }; }
    export async function toldByNotifier(body: unknown) { const r = await send(body); const _data = await notifyingBody(r); return r.ok; }
    export async function toldByReporterGet(body: unknown) { const r = await send(body); const _data = await reporterGetBody(r); return r.ok; }
    export async function toldByCb(body: unknown) { const r = await send(body); const _data = await callbackBody(r, showError); return r.ok; }
    export async function toldByHooks(body: unknown, hooks: { onError: (r: Response) => unknown }) { const r = await send(body); const _data = await hooksBody(r, hooks); return r.ok; }
    export async function emptyArrayRefusal(body: unknown) { const r = await send(body); return r.ok ? r.json() : []; }
    export async function byErrorList(body: unknown) { const r = await send(body); const data = await bodyOf(r); return r.ok ? { ok: true } : { error: errorOf(data), ok: false }; }
    export async function byBody(body: unknown) { const r = await send(body); const data = Schema.parse(await bodyOf(r)); return { ok: r.ok && data.ok }; }
    export async function toldByBody(body: unknown) { const r = await send(body); const data = await reportedBody(r); return { ok: r.ok && data.ok }; }
    export async function shared(body: unknown) { const data = await requestJson("/api", postInit(body)); return data?.id ?? null; }
    export async function selfAnd(body: unknown) { let ok; const r = await send(body); ok = ok && r.ok; return ok ? r.ok : false; }
    export async function selfOr(body: unknown) { let last; const r = await send(body); last = last || !r.ok; return last ? false : r.ok; }
    export async function toldByHandler(body: unknown) { const r = await send(body).catch(report); return r.ok; }
    export async function twice(body: unknown) { await send(body); const r = await send(body); return r.ok; }
    export async function work(body: unknown) { await db.insert(body); const r = await send(body); return r.ok; }
    export async function nothing(body: unknown) { try { await send(body); } catch { return; } }
    export async function otherRefusal(body: unknown) { try { const r = await send(body); if (!r.ok) return { error: "refused" }; return r.json(); } catch { return null; } }
    export async function byStatus(body: unknown) { try { const r = await send(body); return r.status === 200 ? r.json() : { error: 1 }; } catch { return null; } }
    export async function beacon(body: unknown) { const r = await fetch("/api", { body, keepalive: true, method: "POST" }); return r.ok; }
    export async function nonBeacon(body: unknown) { const r = await fetch("/api", { body, keepalive: false, method: "POST" }); return r.ok; }
    export async function lowerPost(body: unknown) { const r = await fetch("/api", { body, method: "post" }); return r.ok; }
    export async function getByVerb(verb: string) { try { const r = await fetch("/api?verb=" + verb); if (!r.ok) return null; return await r.json(); } catch { return null; } }
    export async function getByFilter(filter: { action: string }) { try { const r = await fetch("/api?action=" + filter.action); if (!r.ok) return null; return await r.json(); } catch { return null; } }
    export async function resetCheck() { const reply = await requestJson("/api/reset", { method: "POST" }); return reply?.reset === true; }
    export async function resetUntested() { const reply = await untested({}); return reply?.reset === true; }
    export async function getCheck() { const reply = await requestJson("/api/status", { method: "GET" }); return reply?.ready === true; }
    export async function destructuredRequest(options: Options) { const { body, method = "GET", url } = options; const r = await fetch(url, { body, method }); return r.ok; }
    export async function wrappedRequest(url: string, init?: RequestInit) { return fetch(new Request(url, init)); }
    export async function postViaRequest(url: string) { try { const r = await wrappedRequest(url, { method: "POST" }); return r.ok; } catch { return false; } }
    export async function injected(fetch: Send) { const r = await fetch("/api", { method: "POST" }); return r.ok; }
  `,
  "lib/index.ts": `export * from "./client"; export { remove as removeRow } from "./client";`,
};
for (const [path, text] of Object.entries(project)) writeFileSync(join(root, path), text);

const names = "api, beacon, bodyVerdict, byBody, byErrorList, bySchema, byStatus, destructuredRequest, disconnect, emptyArrayRefusal, getByFilter, getByVerb, getCheck, injected, lowerPost, nonBeacon, nothing, optional, otherRefusal, postViaRequest, put, remove, rename, reset, resetCheck, resetUntested, rethrowing, save, selfAnd, selfOr, shared, throwing, timed, told, toldByAssign, toldByBody, toldByCb, toldByCount, toldByHandler, toldByHooks, toldByNew, toldByNotice, toldByNotifier, toldByReader, toldByReporterGet, toldByState, toldInside, toldShort, twice, untested, warm, work";
const screen = (body: string, imports = `import { ${names} } from "./client";`) => ({ code: `${imports} export async function run(id, show) { ${body} }`, filename: join(root, "lib", "screen.ts") });
const refusal = (test: ReturnType<typeof screen>, helper: string, given: string, messageId = "discardedRefusal") => ({ ...test, errors: [{ messageId, data: { helper, refusal: given } }] });

ruleTester().run("no-discarded-tagged-outcome: refusal given back by a request helper", rule, {
  valid: [
    screen("if (await remove(id)) show();"),
    screen("const ok = await remove(id); show(ok);"),
    screen("show(); await remove(id);"),
    screen("if (id) { await remove(id); return; } show();"),
    screen("await remove(id); return;"),
    screen("try { await remove(id); show(); } catch {}"),
    screen("await remove(id).catch(() => {}); show();"),
    screen("remove(id); show();"),
    screen("void remove(id); show();"),
    screen("remove(id).then(() => show());"),
    screen("await remove(id); show();", 'import { remove } from "client";'),
    screen("await remove(id); show();", 'import { remove } from "./missing";'),
    screen("await id.remove(id); show();"),
    screen("await optional(id, {}); show();"),
    screen("await optional(id, { method: 'GET' }); show();"),
    screen("await optional(id, { keepalive: true, method: 'POST' }); show();"),
    screen("await put(id, 'GET'); show();"),
    screen("await getByVerb('DELETE'); show();"),
    screen("await getByFilter({ action: 'PATCH' }); show();"),
    screen("await getCheck(); show();"),
    screen("await destructuredRequest({ url: id }); show();"),
    screen("await remove(id).catch(() => {}).finally(() => show()); show();"),
    screen("const send = async (opts) => { let { method = 'POST', url } = opts; method = 'GET'; const r = await fetch(url, { method }); return r.ok; }; await send({ url: id }); show();"),
    screen("const send = async (url, debug) => { if (debug) { const { method } = { method: 'POST' }; console.log(method); } const method = 'GET'; const r = await fetch(url, { method }); return r.ok; }; await send(id, false); show();"),
    screen("const send = async (method) => { if (method.length > 0) { const method = 'GET'; const r = await fetch(id, { method }); return r.ok; } return false; }; await send('POST'); show();"),
    screen("const send = async (method) => { method = 'GET'; const r = await fetch(id, { method }); return r.ok; }; await send('POST'); show();"),
    screen("const send = async (url) => { const init = { method: 'POST' }; init.method = 'GET'; const r = await fetch(url, init); return r.ok; }; await send(id); show();"),
    screen("const send = async (url, init) => { const r = await fetch(url, init); return r.ok; }; const init = { method: 'POST' }; init.keepalive = true; await send(id, init); show();"),
    screen("const buildInit = (ro) => { const init = { method: 'POST' }; if (ro) init.method = 'GET'; return init; }; const send = async (url, ro) => { const r = await fetch(url, buildInit(ro)); return r.ok; }; await send(id, true); show();"),
    screen("const buildInit = (flag) => { if (flag) return { method: 'POST' }; }; const send = async (url, flag) => { const r = await fetch(url, buildInit(flag)); return r.ok; }; await send(id, false); show();"),
    screen("const buildInit = (flag) => { if (flag) return { method: 'GET' }; return { method: 'POST' }; }; const send = async (url, flag) => { const r = await fetch(url, buildInit(flag)); return r.ok; }; await send(id, false); show();"),
    screen("const send = async (url) => { const init = { method: 'POST' }; Object.assign(init, { keepalive: true }); const r = await fetch(url, init); return r.ok; }; await send(id); show();"),
    screen("const send = async (url, keepalive = true) => { const r = await fetch(url, { method: 'POST', keepalive }); return r.ok; }; const opts = {}; await send(id, opts.keepalive); show();"),
    screen("const send = async ({ url, mode = 'no-cors' }) => { const r = await fetch(url, { method: 'POST', mode }); return r.ok; }; await send({ url: id, mode: undefined }); show();"),
    screen("const send = async (url, flag) => { const r = await fetch(url, { ...(flag ? { keepalive: true } : {}), method: 'POST' }); return r.ok; }; await send(id, true); show();"),
    screen("const send = async (url, flag) => { const r = await fetch(url, { ...(flag ? { mode: 'no-cors' } : {}), method: 'POST' }); return r.ok; }; await send(id, true); show();"),
    screen("const send = async (url) => { const s0 = { keepalive: true }; const s1 = { ...s0, ...s0 }; const s2 = { ...s1, ...s1 }; const s3 = { ...s2, ...s2 }; const s4 = { ...s3, ...s3 }; const s5 = { ...s4, ...s4 }; const r = await fetch(url, { ...s5, method: 'POST' }); return r.ok; }; await send(id); show();"),
    screen("const send = async (url) => { const r = await fetch(url, { method: 'POST', mode: 'no-cors' }); return r.ok; }; await send(id); show();"),
    screen("const send = async (url, flag) => { const r = await fetch(url, flag ? { method: 'POST' } : { method: 'GET' }); return r.ok; }; await send(id, true); show();"),
    screen("const send = async (url, flag) => { const r = await fetch(url, { method: flag ? 'POST' : 'GET' }); return r.ok; }; await send(id, true); show();"),
    screen("const send = async (url, k) => { const r = await fetch(url, { method: 'POST', [k]: 'GET' }); return r.ok; }; await send(id, 'method'); show();"),
    screen("const send = async (...args) => { const r = await fetch(...args); return r.ok; }; await send(id, { method: 'POST' }); show();"),
    screen("const send = async (url, init = { method: 'POST' }) => { const r = await fetch(url, init); return r.ok; }; await send(...id); show();"),
    screen("const send = async (url) => { const { init } = { init: { method: 'POST' } }; init.method = 'GET'; const r = await fetch(url, init); return r.ok; }; await send(id); show();"),
    screen("const send = async (method) => { for (const method of ['GET']) { const r = await fetch(id, { method }); return r.ok; } return false; }; await send('POST'); show();"),
    screen("const send = async (url) => { const init = { method: 'POST' }; Object.assign(init as RequestInit, { method: 'GET' }); const r = await fetch(url, init); return r.ok; }; await send(id); show();"),
    screen("const send = async (url) => { const init = { method: 'POST' }; const draft = init as RequestInit; draft.method = 'GET'; const r = await fetch(url, init); return r.ok; }; await send(id); show();"),
    screen("const send = async (url, init) => { init.method = 'GET'; const r = await fetch(url, init); return r.ok; }; await send(id, { method: 'POST' }); show();"),
    screen("const resetParen = async () => { const reply = await rename(id); return (reply?.nested)!.reset === true; }; await resetParen(); show();"),
    screen("class Request { constructor(u, m) {} } const send = async (url) => { const r = await fetch(new Request(url, { method: 'POST' })); return r.ok; }; await send(id); show();"),
    screen("const send = async (url) => { const r = await fetch(new Request(url, { method: 'POST' }), { method: 'GET' }); return r.ok; }; await send(id); show();"),
    screen("const resetOrThrow = async () => { const reply = await rename(id); return reply!.nested?.reset === true; }; await resetOrThrow(); show();"),
    screen("const resetDirect = async () => { const r = await fetch(id, { method: 'POST' }); return r?.custom === true; }; await resetDirect(); show();"),
    ...["warm", "throwing", "rethrowing", "told", "toldInside", "toldShort", "toldByState", "toldByCount", "toldByAssign", "toldByBody", "toldByCb", "toldByHooks", "toldByNew", "toldByNotice", "toldByNotifier", "toldByReader", "toldByReporterGet", "toldByHandler", "twice", "work", "nothing", "otherRefusal", "emptyArrayRefusal", "byStatus", "beacon", "injected"]
      .map((helper) => screen(`await ${helper}(id); show();`)),
    screen("const post = async () => { try { const r = await fetch(id, { method: 'POST' }); return r.ok; } catch (error) { setError(error); return false; } }; await post(); show();"),
    screen("let failed = 0; const post = async () => { const r = await fetch(id, { method: 'POST' }); if (!r.ok) failed++; return r.ok; }; await post(); show(failed);"),
    { ...screen(""), code: 'import { save } from "./client"; export function useRows(useSave, close) { const save = useSave({ onError: "toast" }); const post = async (id) => { const ok = await save(id, { method: "POST" }); return ok; }; return async () => { await post(1); close(); }; }' },
    { ...screen(""), code: "export function client(fetch, close) { const post = async () => { const r = await fetch('/a', { method: 'POST' }); return r.ok; }; return async () => { await post(); close(); }; }" },
    { ...screen("await remove(id); show();"), filename: join(root, "lib", "screen.test.ts") },
  ],
  invalid: [
    refusal(screen("await remove(id); show();"), "remove", "`false`"),
    refusal(screen("await remove(id); show();", 'import { remove } from "@/lib/client";'), "remove", "`false`"),
    refusal(screen("await removeRow(id); show();", 'import { removeRow } from "./index";'), "removeRow", "`false`"),
    refusal(screen("await all.remove(id); show();", 'import * as all from "@/lib";'), "all.remove", "`false`"),
    refusal(screen("await save(id); show();"), "save", "`false`"),
    refusal(screen("await rename(id); show();"), "rename", "`null`"),
    refusal(screen("await reset(); show();"), "reset", "`false`"),
    refusal(screen("await disconnect(); show();"), "disconnect", "`false`"),
    refusal(screen("await api.patch(id); show();"), "api.patch", "`{ ok: false }`"),
    refusal(screen("await put(id); show();"), "put", "`null`"),
    refusal(screen("await optional(id, { method: 'POST' }); show();"), "optional", "`{ ok: false }`"),
    refusal(screen("await optional(id, { keepalive: false, method: 'POST' }); show();"), "optional", "`{ ok: false }`"),
    refusal(screen("await nonBeacon(id); show();"), "nonBeacon", "`false`"),
    refusal(screen("await lowerPost(id); show();"), "lowerPost", "`false`"),
    refusal(screen("await resetCheck(); show();"), "resetCheck", "`false`"),
    refusal(screen("await resetUntested(); show();"), "resetUntested", "`false`", "discardedUntestedAnswer"),
    refusal(screen("await destructuredRequest({ method: 'DELETE', url: id }); show();"), "destructuredRequest", "`false`"),
    refusal(screen("await postViaRequest(id); show();"), "postViaRequest", "`false`"),
    refusal(screen("const buildInit = () => { const headers = {}; return { headers, method: 'POST' }; }; const send = async (url) => { const r = await fetch(url, buildInit()); return r.ok; }; await send(id); show();"), "send", "`false`"),
    refusal(screen("const send = async (url, flag) => { const r = await fetch(url, flag ? { method: 'PUT' } : { method: 'POST' }); return r.ok; }; await send(id, true); show();"), "send", "`false`"),
    refusal(screen("const send = async (url, flag) => { const r = await fetch(url, { method: flag ? 'PUT' : 'PATCH' }); return r.ok; }; await send(id, true); show();"), "send", "`false`"),
    refusal(screen("const send = async (url, flag) => { const r = await fetch(url, { ...(flag ? { headers: {} } : {}), method: 'POST', mode: 'cors' }); return r.ok; }; await send(id, true); show();"), "send", "`false`"),
    refusal(screen("const send = async (url) => { const m = null ?? 'POST'; const r = await fetch(url, { method: m }); return r.ok; }; await send(id); show();"), "send", "`false`"),
    refusal(screen("const send = async (url) => { const m = '' || 'POST'; const r = await fetch(url, { method: m }); return r.ok; }; await send(id); show();"), "send", "`false`"),
    refusal(screen("await remove(id).finally(() => show()); show();"), "remove", "`false`"),
    refusal(screen("await remove(id).catch(report).finally(() => show()); show();"), "remove", "`false`"),
    refusal(screen("const post = async (c) => { try { const r = await fetch(id, { method: 'POST' }); const a = c ? b : r.ok; const b = c ? a : false; return a; } catch { return false; } }; await post(id); show();"), "post", "`false`"),
    refusal(screen(`const post = async (c) => { try { const r = await fetch(id, { method: "POST" }); const v0 = r.ok ? true : false; ${Array.from({ length: 30 }, (_, index) => `const v${index + 1} = c[${index + 1}] ? v${index} : v${index};`).join(" ")} return v30; } catch { return false; } }; await post(id); show();`), "post", "`false`"),
    refusal(screen("await untested(id); show();"), "untested", "`null`", "discardedUntestedAnswer"),
    refusal(screen("await timed(id); show();"), "timed", "`false`"),
    refusal(screen("await bodyVerdict(id); show();"), "bodyVerdict", "`{ ok: false }`"),
    refusal(screen("await bySchema(id); show();"), "bySchema", "`{ ok: false }`", "discardedUntestedAnswer"),
    refusal(screen("await byBody(id); show();"), "byBody", "`{ ok: false }`"),
    refusal(screen("await byErrorList(id); show();"), "byErrorList", "`{ ok: false }`"),
    refusal(screen("await shared(id); show();"), "shared", "`null`"),
    refusal(screen("await selfAnd(id); show();"), "selfAnd", "`false`"),
    refusal(screen("await selfOr(id); show();"), "selfOr", "`false`"),
    refusal(screen(`const post = async () => { const r = await fetch(id, { method: "POST" }); const b0 = r.ok; ${Array.from({ length: 40 }, (_, index) => `const b${index + 1} = b${index} && b${index};`).join(" ")} return b40; }; await post(); show();`), "post", "`false`"),
    refusal(screen("const url = '/a'; const inner = async () => { const r = await fetch(url, { method: 'POST' }); return r.ok; }; const post = async () => inner(); await post(); show();"), "post", "`false`"),
    refusal(screen("try { await remove(id); } finally { show(); }"), "remove", "`false`"),
    refusal(screen("try { await remove(id); show(); } catch { fail(); }"), "remove", "`false`"),
    refusal(screen("await remove(id).catch(report); show();"), "remove", "`false`"),
    refusal(screen("if (id) await remove(id); show();"), "remove", "`false`"),
    refusal(screen("const patch = useCallback(async (fields) => { const row = await rename(fields); if (row) setRow(row); return row; }, []); await patch(id); show();"), "patch", "`null`"),
    refusal(screen("const post = (body) => fetch('/api', { body, method: 'POST' }); const send = async () => { const r = await fetch(id, { method: 'POST' }); return r.ok; }; await send(); show(post);"), "send", "`false`"),
    refusal(screen("await send(id, { method: 'DELETE' }); show();", "export const send = (path, init) => request(path, init); const request = async (path, init) => { const response = await fetch(path, init); return response; };"), "send", "a `Response` whose `ok` is `false`"),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-discarded-tagged-outcome"])).resolves.toBeGreaterThan(0);
});
