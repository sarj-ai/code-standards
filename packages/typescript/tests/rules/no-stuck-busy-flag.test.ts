import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import { afterAll } from "vitest";

import rule from "../../src/rules/no-stuck-busy-flag.js";
import { ruleTester } from "./_tester.js";

const component = (body: string): string =>
  `import { useState } from "react";\ndeclare function save(): Promise<void>;\nexport function useSave() {\n  const [saving, setSaving] = useState(false);\n  ${body}\n  return saving;\n}\n`;

ruleTester().run("no-stuck-busy-flag", rule, {
  valid: [
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); try { await save(); } finally { setSaving(false); } };") },
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); await save().catch(() => undefined); setSaving(false); };") },
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); try { await save(); } catch { return; } setSaving(false); };") },
    { filename: "src/save.tsx", code: `${component("const run = async () => { setSaving(true); await settle(); setSaving(false); };")}async function settle() { try { await save(); } catch { return; } }\n` },
    { filename: "src/save.tsx", code: "declare function save(): Promise<void>;\nexport async function run(setSaving: (value: boolean) => void) { setSaving(true); await save(); setSaving(false); }\n" },
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); await new Promise((resolve) => setTimeout(resolve, 800)); setSaving(false); };") },
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); await new Promise((resolve) => { setTimeout(resolve, 800); }); setSaving(false); };") },
    { filename: "src/save.tsx", code: component("const run = async (cond: boolean) => { if (cond) { setSaving(true); return; } await save(); setSaving(false); };") },
    { filename: "src/save.tsx", code: component("const run = async (cond: boolean) => { if (cond) { setSaving(true); throw new Error('stop'); } await save(); setSaving(false); };") },
    { filename: "src/save.tsx", code: component("const run = async (cond: boolean) => { for (const x of [1]) { if (cond) { setSaving(true); break; } await save(); setSaving(false); } };") },
    { filename: "src/save.tsx", code: component("const run = async (cond: boolean) => { for (const x of [1]) { if (cond) { setSaving(true); continue; } await save(); setSaving(false); } };") },
    { filename: "src/save.tsx", code: component("const run = async (cond: boolean, other: boolean) => { if (cond) { setSaving(true); if (other) return; else throw new Error('stop'); } await save(); setSaving(false); };") },
    { filename: "src/save.tsx", code: component("const run = async (cond: boolean) => { if (cond) { setSaving(true); setSaving(false); } await save(); setSaving(false); };") },
    { filename: "src/save.tsx", code: component("const run = async (cond: boolean) => { if (cond) { setSaving(true); try { await save(); } finally { setSaving(false); } } await save(); setSaving(false); };") },
    { filename: "src/save.tsx", code: component("const run = async (cond: boolean) => { if (cond) setSaving(true); try { await save(); } finally { setSaving(false); } };") },
    { filename: "src/save.tsx", code: component("const run = async (cond: boolean) => { try { if (cond) setSaving(true); await save(); setSaving(false); } finally { setSaving(false); } };") },
    { filename: "src/save.tsx", code: component("const run = async (cond: boolean) => { if (cond) { setSaving(true); console.log('start'); } setSaving(false); };") },
    { filename: "src/save.tsx", code: component("const run = async (navigate: () => void) => { setSaving(true); const ok = await save(); if (!ok) { setSaving(false); return; } navigate(); };") },
    { filename: "src/save.tsx", code: component("const run = async (sync: boolean) => { if (sync) setSaving(true); await save(); if (sync) setSaving(false); };") },
  ],
  invalid: [
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); await new Promise((resolve) => setTimeout(resolve, 800)); await save(); setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); await new Promise((resolve, reject) => setTimeout(reject, 800)); setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); await save(); setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async () => { try { setSaving(true); await save(); setSaving(false); } catch (error) { throw error; } };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async (sync: boolean) => { if (sync) setSaving(true); await save(); setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async (sync: boolean) => { if (sync) { setSaving(true); } await save(); setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async (cached: boolean) => { if (cached) return; else setSaving(true); await save(); setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async (a: boolean, b: boolean) => { if (a) return; else if (b) { setSaving(true); } await save(); setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async (cond: boolean) => { if (cond) { setSaving(true); await save(); setSaving(false); } await save(); setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async (cond: boolean) => { if (cond) { setSaving(true); await save(); } setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async (early: boolean) => { setSaving(true); if (early) { setSaving(false); return; } await save(); setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
  ],
});

type Helpers = readonly (readonly [string, string])[];

const SETTLING: Helpers = [
  ["bodyInside", "try { const response = await fetch(path); return await response.json(); } catch { return null; }"],
  ["parsedInside", "try { return Schema.parse(await fetch(path)); } catch { return null; }"],
  ["streamedInside", "try { for await (const row of stream(path)) console.log(row); } catch { return; }"],
  ["nestedTry", "try { try { return await fetch(path); } finally { console.log(path); } } catch { return null; }"],
  ["background", "void bodyOutside(path);"],
  ["scheduled", "setTimeout(async () => { await fetch(path); }, 10); return bodyInside(path);"],
  ["caught", "const response = await fetch(path).catch(() => null); return response;"],
  ["delayed", "await new Promise((resolve) => setTimeout(resolve, 10)); return new Promise((resolve) => setTimeout(resolve, 10));"],
  ["grouped", "return (await (bodyInside(path)));"],
  ["callsArrow", "return arrow(path);"],
  ["callsSync", "const label = labelOf(path); return label;"],
  ["literals", 'if (path === "a") return []; if (path === "b") return !path; if (path === "c") return path === "d"; if (path === "e") return `e`; return path ? { path } : 1;'],
  ["callback", "return () => fetch(path);"],
  ["errorValue", 'return new Error("returned");'],
  ["nothing", "return undefined;"],
  ["awaitedParts", 'const answer = await bodyInside(path); let title = ""; title = `t`; if (answer.saved) return answer.saved.at; return title || answer?.name;'],
  ["lateValue", "let answer; answer = await bodyInside(path); return answer.name;"],
  ["guarded", "const saved = await bodyInside(path); return queue.isOpen && saved;"],
  ["safelyParsed", "const parsed = Schema.safeParse(await bodyInside(path)); return parsed.success ? parsed.data : null;"],
  ["nested", "try { try { await fetch(path); } finally { await fetch(path); } } catch { return; }"],
  ["looped", "for (const row of rows(path)) console.log(row);"],
  ["filled", "const answer = {}; answer.task = fetch(path); return answer;"],
];

const REJECTING: Helpers = [
  ["bodyOutside", "let response; try { response = await fetch(path); } catch { return null; } return await response.json();"],
  ["bodyReturned", "try { const response = await fetch(path); return response.json(); } catch { return null; }"],
  ["inBranch", "try { return path ? fetch(path) : null; } catch { return null; }"],
  ["inElse", "try { return path ? null : fetch(path); } catch { return null; }"],
  ["onTheLeft", "try { return fetch(path) ?? null; } catch { return null; }"],
  ["onTheRight", "try { return null ?? fetch(path); } catch { return null; }"],
  ["inAnd", "try { return path && fetch(path); } catch { return null; }"],
  ["variable", "try { const request = fetch(path); return request; } catch { return null; }"],
  ["letVariable", "let request = null; try { request = fetch(path); } catch { return null; } return request;"],
  ["overwritten", "let request = fetch(path); if (path) request = null; return request;"],
  ["moduleAssigned", "pending = null; return pending;"],
  ["chained", "await fetch(path).then(() => null);"],
  ["callMember", "const held = start(path); return held.done;"],
  ["member", "try { return queue.task; } catch { return null; }"],
  ["variableMember", "const held = { task: fetch(path) }; return held.task;"],
  ["destructured", "const { done } = { done: fetch(path) }; return done;"],
  ["destructuredLater", "let done = null; ({ done } = { done: fetch(path) }); return done;"],
  ["moduleVariable", "return pending;"],
  ["parameter", "return path;"],
  ["tagged", "try { return sql`select ${path}`; } catch { return null; }"],
  ["dynamicImport", 'try { return import("./other"); } catch { return null; }'],
  ["comma", "try { return (console.log(path), fetch(path)); } catch { return null; }"],
  ["assigned", "let last = null; try { return (last = fetch(path)); } catch { return null; }"],
  ["optionalCall", "try { return queue?.load(); } catch { return null; }"],
  ["mapped", "return fetch(path).then((response) => response);"],
  ["loopName", "for (const row of rows(path)) return row; return null;"],
  ["loopTarget", "let row = null; for (row of rows(path)) console.log(row); return row;"],
  ["caughtName", "try { await fetch(path); return null; } catch (error) { return error; }"],
  ["rejected", "return new Promise((resolve, reject) => setTimeout(reject, 10));"],
  ["awaitedRejection", "await new Promise((resolve, reject) => setTimeout(reject, 10));"],
  ["awaitedVariable", "const request = fetch(path); await request;"],
  ["rethrown", 'try { await fetch(path); } catch (error) { throw new Error("failed", { cause: error }); }'],
  ["onlyFinally", "try { await fetch(path); } finally { console.log(path); }"],
  ["awaitInCatch", 'try { await fetch(path); } catch { await fetch("/log"); }'],
  ["awaitInFinally", 'try { await fetch(path); } catch { return; } finally { await fetch("/log"); }'],
  ["thrown", 'if (path === "") throw new Error("empty");'],
  ["streamed", "for await (const row of stream(path)) console.log(row);"],
  ["parsed", "const value = Schema.parse(path); console.log(value);"],
  ["syncThrow", "check(path);"],
  ["caughtAndThrown", "await fetch(path).catch((error) => { throw error; });"],
  ["caughtElsewhere", "await fetch(path).catch(report);"],
  ["shadowed", "const bodyInside = fetch; await bodyInside(path);"],
  ["shadowedByFunction", "async function bodyInside() { throw new Error(path); } await bodyInside();"],
  ["shadowedInCatch", "try { await fetch(path); } catch (bodyInside) { await bodyInside(); }"],
  ["cycle", "await cycleBack(path);"],
  ["cycleBack", "await cycle(path);"],
];

const project = mkdtempSync(join(tmpdir(), "stuck-busy-flag-"));
afterAll(() => rmSync(project, { recursive: true, force: true }));
for (const [path, source] of [
  ["shared/http.ts", "export async function outside() { try { await fetch('/'); } catch { return; } }"],
  ["app/package.json", "{}"],
  ["app/tsconfig.json", '{ "compilerOptions": { "paths": { "@/*": ["./src/*"] } } }'],
  ["app/src/http.ts", `
    ${[...SETTLING, ...REJECTING].map(([name, body]) => `export async function ${name}(path: string) { ${body} }`).join("\n")}
    export const arrow = async (path: string) => bodyInside(path);
    export const rejectingArrow = async (path: string) => fetch(path);
    export async function defaulted(path: string, options = JSON.parse(path)) { console.log(options); }
    export async function calledParameter(bodyInside: () => Promise<void>) { await bodyInside(); }
    export async function* generated(path: string) { yield path; }
    export let replaced = async (path: string) => bodyInside(path);
    function check(value: string) { if (value === "") throw new Error("empty"); }
    function labelOf(value: string) { return \`label \${value}\`; }
    async function notExported() { return null; }
    const queue = { task: fetch("/") };
    let pending = fetch("/");
    const label = <string>"label";
  `],
  ["app/src/view.tsx", "export async function shown() { return null; } export const View = () => <p />;"],
  ["app/src/api.ts", `
    import { bodyInside as send, bodyOutside } from "@/http";
    import { missing } from "missing-package";
    export { client as reExportedClient } from "./client";
    export async function save() { const saved = await send("/save"); return saved; }
    export async function load() { await bodyOutside("/load"); }
    export async function find() { await missing("/find"); }
    async function internal() { return null; }
    export { internal as renamed };
    export default async function byDefault() { return null; }
  `],
  ["app/src/client.ts", `
    import { bodyInside } from "@/http";
    const extra = { start: () => fetch("/") };
    const dynamicKey = "start";
    const syncClient = Object.freeze({ boom() { throw new Error("boom"); } });
    export const client = Object.freeze({
      start: async (path: string) => bodyInside(path),
      async method(path: string) { try { await fetch(path); return { ok: true }; } catch { return { ok: false }; } },
      ref: bodyInside,
      bad: async (path: string) => fetch(path),
      overwritten: async () => null,
      ["overwritten"]: async (path: string) => fetch(path),
    });
    export const withSpreadBefore = Object.freeze({ ...extra, afterSpread: async () => null });
    export const wrappedClient = (Object.freeze({ start: async () => null } as const)) satisfies Record<string, unknown>;
    export const withSpreadAfter = Object.freeze({ start: async () => null, ...extra });
    export const withDynamicKeyAfter = Object.freeze({ start: async () => null, [dynamicKey]: () => fetch("/") });
    export const withGetter = Object.freeze({ get start() { return async () => null; } });
    export const unfrozen = { start: async () => null };
    export let mutableClient = Object.freeze({ start: async () => null });
    export const selfClient = Object.freeze({
      boom() { throw new Error("boom"); },
      async helper() { return null; },
      async start() { this.boom(); return null; },
      async safeStart() { return this.helper(); },
    });
    export async function callsClient() { return client.start("/save"); }
    export async function callsSyncThrow() { syncClient.boom(); return null; }
  `],
  ["app/src/shadowed-object.ts", `
    const Object = { freeze: <T>(value: T) => value };
    export const fakeClient = Object.freeze({ start: async () => null });
  `],
] as const) {
  mkdirSync(dirname(join(project, path)), { recursive: true });
  writeFileSync(join(project, path), source);
}

const page = (call: string, imports = "", local = ""): { name: string; filename: string; code: string } => ({
  name: `${imports} ${local} ${call}`,
  filename: join(project, "app/src/page.tsx"),
  code: `import React, { useCallback, useState } from "react";
${imports}
export function useSave(task: Promise<void>, onSave: () => Promise<void>) {
  const [saving, setSaving] = useState(false);
  ${local}
  const run = async () => { setSaving(true); await ${call}; setSaving(false); };
  return { run, saving };
}
`,
});
const imported = (name: string, source = "./http") => page(`${name}("/save")`, `import { ${name} } from "${source}";`);
const HTTP = 'import { bodyInside, bodyOutside } from "@/http";';

ruleTester().run("no-stuck-busy-flag with helpers", rule, {
  valid: [
    ...[...SETTLING.map(([name]) => name), "arrow"].map((name) => imported(name)),
    ...["save", "renamed"].map((name) => imported(name, "@/api")),
    imported("shown", "./view"),
    page("send()", 'import send from "./api";'),
    page("send()", HTTP, 'async function send() { await bodyInside("/"); }'),
    page("send()", HTTP, 'const send = async () => bodyInside("/");'),
    page("send()", HTTP, 'const send = useCallback(async () => { await bodyInside("/"); }, []);'),
    page("send()", HTTP, 'const send = React.useCallback(async () => { await bodyInside("/"); }, []);'),
    page('client.start("/")', 'import { client } from "./client";'),
    page('client.method("/")', 'import { client } from "./client";'),
    page('client.ref("/")', 'import { client } from "./client";'),
    page("withSpreadBefore.afterSpread()", 'import { withSpreadBefore } from "./client";'),
    page("wrappedClient.start()", 'import { wrappedClient } from "./client";'),
    page('reExportedClient.start("/")', 'import { reExportedClient } from "@/api";'),
    page("callsClient()", 'import { callsClient } from "./client";'),
    page("selfClient.safeStart()", 'import { selfClient } from "./client";'),
    page("local.start()", HTTP, 'const local = Object.freeze({ async start() { await bodyInside("/"); } });'),
  ],
  invalid: [
    ...[...REJECTING.map(([name]) => name), "rejectingArrow", "defaulted", "calledParameter", "generated", "replaced", "notExported"].map((name) => imported(name)),
    ...["load", "find"].map((name) => imported(name, "@/api")),
    imported("outside", "../../shared/http"),
    page('http.bodyInside("/")', 'import * as http from "./http";'),
    page('client.bad("/")', 'import { client } from "./client";'),
    page('client.overwritten("/")', 'import { client } from "./client";'),
    page("withSpreadAfter.start()", 'import { withSpreadAfter } from "./client";'),
    page("withDynamicKeyAfter.start()", 'import { withDynamicKeyAfter } from "./client";'),
    page("withGetter.start()", 'import { withGetter } from "./client";'),
    page("unfrozen.start()", 'import { unfrozen } from "./client";'),
    page("mutableClient.start()", 'import { mutableClient } from "./client";'),
    page("fakeClient.start()", 'import { fakeClient } from "./shadowed-object";'),
    page("callsSyncThrow()", 'import { callsSyncThrow } from "./client";'),
    page("selfClient.start()", 'import { selfClient } from "./client";'),
    page('client["start"]("/")', 'import { client } from "./client";'),
    page('client?.start("/")', 'import { client } from "./client";'),
    page("local.start()", "", 'const Object = { freeze: (v: unknown) => v }; const local = Object.freeze({ start: async () => null });'),
    page("local.start()", "", 'const local = { start: async () => null };'),
    page("api.start()", "", 'const { api } = Object.freeze({ api: { start: () => fetch("/") }, start: async () => null });'),
    page("task"),
    page("onSave()"),
    page("onSave()", "", "const other = async () => { try { await task; } catch { return; } };"),
    page("send()", HTTP, 'let send = async () => bodyInside("/");'),
    page("send()", HTTP, 'const send = useCallback(async () => { await bodyOutside("/"); }, []);'),
    page("send()", HTTP, 'const send = debounce(async () => { await bodyInside("/"); });'),
  ].map((testCase) => ({ ...testCase, errors: [{ messageId: "stuckFlag" }] })),
});
