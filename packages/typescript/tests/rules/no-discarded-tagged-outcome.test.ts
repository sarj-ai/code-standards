// vitest: shared-module-graph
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
    discarded("const send = (path, init) => fetch(path, { method: 'POST', ...init }); await send(url);"),
    discarded("const send = (method, path) => fetch(path, { method }); await send('DELETE', url);"),
    discarded("const send = (path, method = 'POST') => fetch(path, { method }); await send(url);"),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-discarded-tagged-outcome"])).resolves.toBeGreaterThan(0);
});
