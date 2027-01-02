import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-browser-iterator-helper.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const TEMP = mkdtempSync(join(tmpdir(), "browser-iterator-helper-"));
afterAll(() => rmSync(TEMP, { recursive: true, force: true }));

function project(name: string, manifest: string): string {
  const directory = join(TEMP, name);
  mkdirSync(directory, { recursive: true });
  writeFileSync(join(directory, "package.json"), manifest);
  return directory;
}

const PURE_SPA = project("pure-spa", '{ "dependencies": { "react": "19.0.0", "react-dom": "19.0.0" } }');
const VUE_SPA = project("vue-spa", '{ "dependencies": { "vue": "3.5.0" } }');
const NEXT_APP = project("next-app", '{ "dependencies": { "next": "16.0.0", "react": "19.0.0", "react-dom": "19.0.0" } }');
const WORKER_SPA = project("worker-spa", '{ "dependencies": { "preact": "10.25.0" }, "devDependencies": { "wrangler": "4.0.0" } }');
const NODE_PKG = project("node-pkg", '{ "dependencies": { "zod": "4.0.0" } }');

const client = (code: string) => `"use client";\n${code}`;

const toArrayHit = () => [{ messageId: "toArray" }];
const flatMapHit = () => [{ messageId: "flatMap" }];
const shortCircuitHit = (method: string) => [{ messageId: "shortCircuit", data: { method } }];
const transformHit = (method: string) => [{ messageId: "transform", data: { method } }];
const fromHit = () => [{ messageId: "iteratorFrom" }];
const concatHit = () => [{ messageId: "iteratorConcat" }];
const ctorHit = () => [{ messageId: "iteratorConstructor" }];
const extendsHit = () => [{ messageId: "iteratorExtends" }];

ruleTester({ lang: "tsx" }).run("no-browser-iterator-helper", rule, {
  valid: [
    {
      name: "server component in Next.js without use client or hooks",
      filename: join(NEXT_APP, "src/app/page.tsx"),
      code: "export function list(m: Map<string, number>) { return m.values().toArray(); }",
    },
    {
      name: "Next.js route handler",
      filename: join(NEXT_APP, "src/app/api/items/route.ts"),
      code: "export function GET(m: Map<string, number>) { return m.values().toArray(); }",
    },
    {
      name: "node package without browser UI dependency",
      filename: join(NODE_PKG, "src/index.ts"),
      code: "export function list(m: Map<string, number>) { return m.values().toArray(); }",
    },
    {
      name: "hybrid worker and SPA package without client directive or hook",
      filename: join(WORKER_SPA, "src/console/api.ts"),
      code: "export function list(m: Map<string, number>) { return m.values().toArray(); }",
    },
    {
      name: "worker directory in pure SPA package",
      filename: join(PURE_SPA, "worker/index.ts"),
      code: "export function list(m: Map<string, number>) { return m.values().toArray(); }",
    },
    {
      name: "tools directory in pure SPA package",
      filename: join(PURE_SPA, "tools/seed.ts"),
      code: "export function list(m: Map<string, number>) { return m.values().toArray(); }",
    },
    {
      name: "chathost directory in pure SPA package",
      filename: join(PURE_SPA, "chathost/host.ts"),
      code: "export function list(m: Map<string, number>) { return m.values().toArray(); }",
    },
    {
      name: "testing directory excluded even with use client",
      filename: join(NEXT_APP, "src/lib/testing/memory-store.ts"),
      code: client("export function list(m: Map<string, number>) { return m.values().toArray(); }"),
    },
    {
      name: "use server directive excludes file",
      filename: join(PURE_SPA, "src/actions.ts"),
      code: '"use server";\nexport function list(m: Map<string, number>) { return m.values().toArray(); }',
    },
    {
      name: "node: import excludes SPA file",
      filename: join(PURE_SPA, "src/read.ts"),
      code: 'import { readFileSync } from "node:fs";\nexport function list(m: Map<string, number>) { void readFileSync; return m.values().toArray(); }',
    },
    {
      name: "next/headers import excludes components file",
      filename: join(NEXT_APP, "src/components/server-header.tsx"),
      code: 'import { headers } from "next/headers";\nexport async function Header(m: Map<string, number>) { void headers; return m.values().toArray(); }',
    },
    {
      name: "next/server import excludes client file",
      filename: join(NEXT_APP, "src/client/proxy.ts"),
      code: 'import { NextResponse } from "next/server";\nexport function run(m: Map<string, number>) { void NextResponse; return m.values().toArray(); }',
    },
    {
      name: "server path import excludes components file",
      filename: join(NEXT_APP, "src/components/shell/page.tsx"),
      code: 'import { loadSession } from "@/lib/server/session";\nexport function Shell(m: Map<string, number>) { void loadSession; return m.values().toArray(); }',
    },
    {
      name: "async PascalCase RSC under components directory is excluded",
      filename: join(NEXT_APP, "src/components/shell/app-shell.tsx"),
      code: "export async function AppShell({ m }: { m: Map<string, number> }) { const xs = await Promise.resolve(m.values().toArray()); return xs.length; }",
    },
    {
      name: "default exported async RSC under components directory is excluded",
      filename: join(NEXT_APP, "src/components/shell/default-shell.tsx"),
      code: "export default async function Shell({ m }: { m: Map<string, number> }) { const xs = await Promise.resolve(m.values().toArray()); return xs.length; }",
    },
    {
      name: "typeof window check alone does not prove browser execution",
      filename: join(NEXT_APP, "src/app/layout.tsx"),
      code: 'export const isServer = typeof window === "undefined";\nexport function list(m: Map<string, number>) { return m.values().toArray(); }',
    },
    {
      name: "typeof globalThis.document check does not prove browser execution",
      filename: join(NEXT_APP, "src/lib/env.ts"),
      code: 'export const hasDoc = typeof globalThis.document !== "undefined";\nexport function list(m: Map<string, number>) { return m.values().toArray(); }',
    },
    {
      name: "iterator helper inside if typeof window === undefined server branch is skipped",
      filename: join(PURE_SPA, "src/lib/iso.ts"),
      code: 'export function list(m: Map<string, number>) { if (typeof window === "undefined") { return m.values().toArray(); } return [...m.values()]; }',
    },
    {
      name: "iterator helper inside else of if typeof document !== undefined is skipped",
      filename: join(PURE_SPA, "src/lib/iso-doc.ts"),
      code: 'export function list(m: Map<string, number>) { if (typeof document !== "undefined") { return [...m.values()]; } else { return m.values().toArray(); } }',
    },
    {
      name: "iterator helper inside typeof window === undefined logical branch is skipped",
      filename: join(PURE_SPA, "src/lib/iso-logical.ts"),
      code: 'export function list(m: Map<string, number>) { return typeof window === "undefined" ? m.values().toArray() : [...m.values()]; }',
    },
    {
      name: "early-return client guard skips server-only trailing iterator helper",
      filename: join(PURE_SPA, "src/lib/iso-early-return.ts"),
      code: 'export function list(m: Map<string, number>) { if (typeof window !== "undefined") return [...m.values()]; return m.values().toArray(); }',
    },
    {
      name: "early-return Iterator feature guard skips trailing instance and static helpers",
      filename: join(NEXT_APP, "src/components/early-return-guard.tsx"),
      code: client('export function list(m: Map<string, number>) { if (typeof Iterator === "undefined") return [...m.values()]; return m.values().toArray(); }\nexport function fromGuard(xs: Iterable<number>) { if (typeof Iterator.from !== "function") return Array.from(xs); return Iterator.from(xs); }'),
    },
    {
      name: "instance typeof method guard and optional-call fallback are skipped",
      filename: join(NEXT_APP, "src/components/instance-guard.tsx"),
      code: client('export function viaTypeof(m: Map<string, number>) { const it = m.values(); return typeof it.toArray === "function" ? it.toArray() : [...it]; }\nexport function viaEarlyReturn(m: Map<string, number>) { const it = m.values(); if (typeof it.toArray !== "function") return [...it]; return it.toArray(); }\nexport function viaOptionalCall(m: Map<string, number>) { return m.values().toArray?.() ?? [...m.values()]; }'),
    },
    {
      name: "feature-detected Iterator.from inside if typeof Iterator !== undefined is skipped",
      filename: join(NEXT_APP, "src/components/feature-guard.tsx"),
      code: client('export function toList(xs: Iterable<number>) { if (typeof Iterator !== "undefined" && typeof Iterator.from === "function") { return Iterator.from(xs).toArray(); } return Array.from(xs); }'),
    },
    {
      name: "feature-detected Iterator.from inside ternary and logical && is skipped",
      filename: join(NEXT_APP, "src/components/feature-expr.tsx"),
      code: client('export const a = typeof Iterator !== "undefined" && Iterator.from([1]);\nexport const b = typeof Iterator.from === "function" ? Iterator.from([1]) : [1];\nexport const c = typeof Iterator === "undefined" ? [1] : Iterator.from([1]);'),
    },
    {
      name: "feature-detected Iterator via in operator is skipped",
      filename: join(NEXT_APP, "src/components/feature-in.tsx"),
      code: client('export function run(xs: number[]) { if ("from" in Iterator) return Iterator.from(xs); return xs; }'),
    },
    {
      name: "feature-detected Iterator.prototype.map.call and extends Iterator are skipped",
      filename: join(NEXT_APP, "src/components/feature-proto.tsx"),
      code: client('export function run(it: IterableIterator<number>) { if (typeof Iterator !== "undefined") { class Sub extends Iterator {} void Sub; return Iterator.prototype.map.call(it, (n: number) => n); } return []; }'),
    },
    {
      name: "feature-detected instance iterator helper call is skipped",
      filename: join(NEXT_APP, "src/components/feature-instance.tsx"),
      code: client('export function run(m: Map<string, number>) { if (typeof Iterator !== "undefined" && typeof Iterator.prototype.toArray === "function") { return m.values().toArray(); } return [...m.values()]; }'),
    },
    {
      name: "explicitly guarded Iterator.concat is skipped",
      filename: join(NEXT_APP, "src/components/feature-concat.tsx"),
      code: client('export function run(a: number[], b: number[]) { if (typeof Iterator !== "undefined" && typeof Iterator.concat === "function") { return Iterator.concat(a, b); } if ("concat" in Iterator) { return Iterator.concat(a, b); } return [...a, ...b]; }'),
    },
    {
      name: "server-only side-effect import excludes file",
      filename: join(PURE_SPA, "src/db.ts"),
      code: 'import "server-only";\nexport function list(m: Map<string, number>) { return m.values().toArray(); }',
    },
    {
      name: "cloudflare: import excludes file",
      filename: join(PURE_SPA, "src/worker.ts"),
      code: 'import { env } from "cloudflare:workers";\nexport function list(m: Map<string, number>) { void env; return m.values().toArray(); }',
    },
    {
      name: "bun: import excludes file",
      filename: join(PURE_SPA, "src/bun-helper.ts"),
      code: 'import { file } from "bun:sqlite";\nexport function list(m: Map<string, number>) { void file; return m.values().toArray(); }',
    },
    {
      name: "shebang script in SPA package",
      filename: join(PURE_SPA, "src/run.ts"),
      code: "#!/usr/bin/env node\nconst m = new Map<string, number>();\nconsole.log(m.values().toArray());",
    },
    {
      name: "config file in SPA package",
      filename: join(PURE_SPA, "vite.config.ts"),
      code: "const m = new Map<string, number>();\nexport default m.values().toArray();",
    },
    {
      name: "minified bundle in public folder",
      filename: join(NODE_PKG, "public/vendor.min.js"),
      code: "const xs = new Map().values().toArray();",
    },
    {
      name: "server folder in SPA package",
      filename: join(PURE_SPA, "server/handler.ts"),
      code: "export function list(m: Map<string, number>) { return m.values().toArray(); }",
    },
    {
      name: "scripts folder in SPA package",
      filename: join(PURE_SPA, "scripts/build.ts"),
      code: "export function list(m: Map<string, number>) { return m.values().toArray(); }",
    },
    {
      name: "e2e folder in SPA package",
      filename: join(PURE_SPA, "e2e/flow.ts"),
      code: "export function list(m: Map<string, number>) { return m.values().toArray(); }",
    },
    {
      name: "plural clients directory in Next.js without client proof",
      filename: join(NEXT_APP, "src/lib/clients/http-client.ts"),
      code: "export function list(m: Map<string, number>) { return m.values().toArray(); }",
    },
    {
      name: "test file with use client",
      filename: join(NEXT_APP, "src/components/panel.test.tsx"),
      code: client("export const xs = new Map().values().toArray();"),
    },
    {
      name: "generated file with use client",
      filename: join(NEXT_APP, "src/generated/panel.tsx"),
      code: client("export const xs = new Map().values().toArray();"),
    },
    {
      name: "type-only import of useState does not prove client",
      filename: join(NEXT_APP, "src/lib/types.ts"),
      code: 'import type { useState } from "react";\nexport type S = typeof useState;\nexport function list(m: Map<string, number>) { return m.values().toArray(); }',
    },
    {
      name: "inline type specifier import of useState does not prove client",
      filename: join(NEXT_APP, "src/lib/inline-types.ts"),
      code: 'import { type useState } from "react";\nexport type S = typeof useState;\nexport function list(m: Map<string, number>) { return m.values().toArray(); }',
    },
    {
      name: "mixed value and type import with type useState does not prove client",
      filename: join(NEXT_APP, "src/lib/mixed-types.ts"),
      code: 'import { Fragment, type useState } from "react";\nexport type S = typeof useState;\nexport function list(m: Map<string, number>) { void Fragment; return m.values().toArray(); }',
    },
    {
      name: "next/navigation redirect does not prove client",
      filename: join(NEXT_APP, "src/app/dashboard/page.tsx"),
      code: 'import { redirect } from "next/navigation";\nexport function Page(m: Map<string, number>) { if (m.size === 0) redirect("/"); return m.values().toArray(); }',
    },
    {
      name: "React namespace import without client hook usage",
      filename: join(NEXT_APP, "src/app/server-card.tsx"),
      code: 'import * as React from "react";\nexport function Card({ m }: { m: Map<string, string> }) { return React.createElement("div", null, m.values().toArray().join(",")); }',
    },
    {
      name: "shadowed window parameter does not trigger DOM global scope",
      filename: join(NEXT_APP, "src/lib/sliding.ts"),
      code: "export function list(window: number, m: Map<string, number>) { void window; return m.values().toArray(); }",
    },
    {
      name: "non-prologue use client string literal is not a directive",
      filename: join(NEXT_APP, "src/lib/not-directive.ts"),
      code: 'export const x = 1;\n"use client";\nexport function list(m: Map<string, number>) { return m.values().toArray(); }',
    },
    {
      name: "Object.keys with one argument returns an array",
      filename: join(NEXT_APP, "src/components/a.tsx"),
      code: client("export function f(o: Record<string, number>) { return Object.keys(o).map((k) => k); }"),
    },
    {
      name: "Object.values with one argument returns an array",
      filename: join(NEXT_APP, "src/components/b.tsx"),
      code: client("export function f(o: Record<string, number>) { return Object.values(o).filter((v) => v > 0); }"),
    },
    {
      name: "Object.entries with one argument returns an array",
      filename: join(NEXT_APP, "src/components/c.tsx"),
      code: client("export function f(o: Record<string, number>) { return Object.entries(o).reduce((a, [, v]) => a + v, 0); }"),
    },
    {
      name: "Object.keys zero arg static non-iterator receiver",
      filename: join(NEXT_APP, "src/components/d.tsx"),
      code: client("export const xs = (Object as unknown as { keys(): number[] }).keys().map((x) => x);"),
    },
    {
      name: "spread and Array.from before array methods are safe",
      filename: join(NEXT_APP, "src/components/e.tsx"),
      code: client("export function f(m: Map<string, number>) { return [...m.values()].filter((n) => n > 0).map((n) => n * 2); }"),
    },
    {
      name: "Array.from on matchAll is safe",
      filename: join(NEXT_APP, "src/components/f.tsx"),
      code: client("export function f(s: string) { return Array.from(s.matchAll(/a/g), (m) => m[0]); }"),
    },
    {
      name: "ES2015 iterator next method is supported",
      filename: join(NEXT_APP, "src/components/g.tsx"),
      code: client("export function f(m: Map<string, number>) { return m.values().next().value; }"),
    },
    {
      name: "values with argument is not a built-in iterator producer",
      filename: join(NEXT_APP, "src/components/h.tsx"),
      code: client("export function f(builder: { values(row: object): number[] }) { return builder.values({ a: 1 }).map((x) => x); }"),
    },
    {
      name: "matchAll with wrong argument count or spread",
      filename: join(NEXT_APP, "src/components/i.tsx"),
      code: client("export function f(x: { matchAll(...args: unknown[]): number[] }, args: unknown[]) { return x.matchAll(...args).map((n) => n); }"),
    },
    {
      name: "local shadowed Iterator variable",
      filename: join(NEXT_APP, "src/components/j.tsx"),
      code: client("const Iterator = { from: (xs: number[]) => xs, concat: (xs: number[]) => xs };\nexport const a = Iterator.from([1]);\nexport const b = Iterator.concat([1]);"),
    },
    {
      name: "imported shadowed Iterator class",
      filename: join(NEXT_APP, "src/components/k.tsx"),
      code: client('import { Iterator } from "./custom-iterator";\nexport const a = new Iterator();\nexport const b = Iterator.from([1]);'),
    },
    {
      name: "parameter shadowed Iterator",
      filename: join(NEXT_APP, "src/components/l.tsx"),
      code: client("export function f(Iterator: { from(xs: number[]): number[] }) { return Iterator.from([1]); }"),
    },
    {
      name: "local object literal with custom non-generator values method",
      filename: join(NEXT_APP, "src/components/m.tsx"),
      code: client("const store = { values() { return [1, 2]; } };\nexport const doubled = store.values().map((n) => n * 2);"),
    },
    {
      name: "local class with custom non-generator values method",
      filename: join(NEXT_APP, "src/components/n.tsx"),
      code: client("class Store { values() { return [1, 2]; } run() { return this.values().map((n) => n * 2); } }\nexport const doubled = new Store().values().map((n) => n * 2);"),
    },
    {
      name: "local class static values method and static this.values()",
      filename: join(NEXT_APP, "src/components/static-custom.tsx"),
      code: client('class Status { static values() { return ["a", "b"]; } static upper() { return this.values().map((s) => s.toUpperCase()); } }\nexport const xs = Status.values().map((s) => s.toLowerCase());'),
    },
    {
      name: "inherited custom values method from local superclass",
      filename: join(NEXT_APP, "src/components/super-custom.tsx"),
      code: client("class Base { values() { return [1, 2]; } }\nclass Sub extends Base {}\nexport const xs = new Sub().values().map((n) => n * 2);"),
    },
    {
      name: "two-hop alias, local factory, this.store, and inline array return type",
      filename: join(NEXT_APP, "src/components/custom-chains.tsx"),
      code: client(
        [
          "const a = { values: () => [1, 2] };",
          "const b = a;",
          "export const x1 = b.values().map((n) => n + 1);",
          "function makeStore() { return { keys() { return ['a']; } }; }",
          "const s = makeStore();",
          "export const x2 = s.keys().map((k) => k);",
          "class Holder { store = { values: () => [1] }; run() { return this.store.values().map((n) => n); } }",
          "export const h = new Holder();",
          "export function useTyped(store: { keys(): readonly string[] }) { return store.keys().map((k) => k); }",
          "interface CustomStore { values(): Array<number>; }",
          "export function useInterface(store: CustomStore) { return store.values().filter((n) => n > 0); }",
          "interface SubStore extends CustomStore { size: number; }",
          "export function useSubInterface(store: SubStore) { return store.values().map((n) => n * 2); }",
          "type IntersectedStore = { keys(): string[] } & { size: number };",
          "export function useIntersection(store: IntersectedStore) { return store.keys().map((k) => k); }",
          "export function useTuple(store: { values(): [string, number] }) { return store.values().map((v) => String(v)); }",
          "export function useNullableArray(store: { values(): string[] | undefined }) { return store.values()?.map((s) => s.trim()); }",
        ].join("\n"),
      ),
    },
    {
      name: "local class instance variable with custom values method",
      filename: join(NEXT_APP, "src/components/o.tsx"),
      code: client("class Store { values = () => [1, 2]; }\nconst s = new Store();\nexport const doubled = s.values().map((n) => n * 2);"),
    },
    {
      name: "async generator is not a sync Iterator",
      filename: join(NEXT_APP, "src/components/p.tsx"),
      code: client("async function* gen() { yield 1; }\nexport const x = (gen() as unknown as { map(fn: (v: number) => number): unknown }).map((n) => n);"),
    },
    {
      name: "reassigned variable is not tracked",
      filename: join(NEXT_APP, "src/components/q.tsx"),
      code: client("export function f(m: Map<string, number>) { let it: unknown = m.values(); it = [1, 2]; return (it as number[]).map((n) => n); }"),
    },
    {
      name: "typeof Iterator feature check without call",
      filename: join(NEXT_APP, "src/components/r.tsx"),
      code: client('export const supported = typeof Iterator !== "undefined";'),
    },
    {
      name: "plain array map is safe",
      filename: join(PURE_SPA, "src/list.ts"),
      code: "export function f(xs: number[]) { return xs.filter((x) => x > 0).map((x) => x * 2); }",
    },
  ],
  invalid: [
    {
      name: "use client with Map values toArray",
      filename: join(NEXT_APP, "src/components/panel.tsx"),
      code: client("export function f(m: Map<string, number>) { return m.values().toArray(); }"),
      errors: toArrayHit(),
    },
    {
      name: "use client with Map keys filter map toArray reports first helper once",
      filename: join(NEXT_APP, "src/components/chain.tsx"),
      code: client("export function f(m: Map<string, number>) { return m.keys().filter((k) => k.length > 0).map((k) => k.toUpperCase()).toArray(); }"),
      errors: transformHit("filter"),
    },
    {
      name: "use client with entries toArray followed by Array map reports toArray once",
      filename: join(NEXT_APP, "src/components/entries.tsx"),
      code: client("export function f(m: Map<string, number>) { return m.entries().toArray().map(([k, v]) => `${k}:${v}`); }"),
      errors: toArrayHit(),
    },
    {
      name: "use client with matchAll map toArray reports once",
      filename: join(NEXT_APP, "src/components/regex.tsx"),
      code: client("export function f(s: string) { return s.matchAll(/\\w+/g).map((m) => m[0]).toArray(); }"),
      errors: transformHit("map"),
    },
    {
      name: "use client with Symbol.iterator and Symbol.matchAll helpers",
      filename: join(NEXT_APP, "src/components/sym.tsx"),
      code: client("export function f(xs: number[], text: string) { const a = xs[Symbol.iterator]().take(2).toArray(); const b = /\\w+/g[Symbol.matchAll](text).toArray(); return [a, b]; }"),
      errors: [...shortCircuitHit("take"), ...toArrayHit()],
    },
    {
      name: "builtin prototype producer call and apply",
      filename: join(NEXT_APP, "src/components/proto-producer.tsx"),
      code: client("export function f(m: Map<string, number>, s: string) { const a = Map.prototype.values.call(m).toArray(); const b = String.prototype.matchAll.call(s, /a/g).map((x) => x[0]).toArray(); return [a, b]; }"),
      errors: [...toArrayHit(), ...transformHit("map")],
    },
    {
      name: "tailored messages for flatMap, shortCircuit, and transform helpers",
      filename: join(NEXT_APP, "src/components/helpers.tsx"),
      code: client(
        [
          "export function f(m: Map<string, number>) {",
          "  const a = m.values().flatMap((n) => [n]);",
          "  const b = m.values().drop(1);",
          "  const c = m.values().some((n) => n > 0);",
          "  const d = m.values().every((n) => n > 0);",
          "  const e = m.values().find((n) => n > 0);",
          "  m.values().forEach((n) => { void n; });",
          "  const g = m.values().reduce((acc, n) => acc + n, 0);",
          "  return { a, b, c, d, e, g };",
          "}",
        ].join("\n"),
      ),
      errors: [
        ...flatMapHit(),
        ...shortCircuitHit("drop"),
        ...shortCircuitHit("some"),
        ...shortCircuitHit("every"),
        ...shortCircuitHit("find"),
        ...shortCircuitHit("forEach"),
        ...transformHit("reduce"),
      ],
    },
    {
      name: "React client hook import without use client directive",
      filename: join(NEXT_APP, "src/app/hooked.tsx"),
      code: 'import { useContext } from "react";\nexport function useItems(m: Map<string, string>) { void useContext; return m.values().toArray(); }',
      errors: toArrayHit(),
    },
    {
      name: "react-dom useFormStatus proves client",
      filename: join(NEXT_APP, "src/app/submit.tsx"),
      code: 'import { useFormStatus } from "react-dom";\nexport function Submit(m: Map<string, string>) { void useFormStatus; return m.values().toArray(); }',
      errors: toArrayHit(),
    },
    {
      name: "next/navigation useRouter proves client",
      filename: join(NEXT_APP, "src/app/nav.tsx"),
      code: 'import { useRouter } from "next/navigation";\nexport function Nav(m: Map<string, string>) { void useRouter; return m.keys().toArray(); }',
      errors: toArrayHit(),
    },
    {
      name: "aliased React client hook import",
      filename: join(NEXT_APP, "src/app/aliased-hook.tsx"),
      code: 'import { useRef as useLocalRef } from "react";\nexport function useItems(m: Map<string, string>) { const r = useLocalRef(null); void r; return m.keys().toArray(); }',
      errors: toArrayHit(),
    },
    {
      name: "React namespace import with client hook call",
      filename: join(NEXT_APP, "src/app/ns-hook.tsx"),
      code: 'import * as React from "react";\nexport function Panel({ m }: { m: Map<string, string> }) { const [v] = React.useState(0); void v; return m.values().toArray(); }',
      errors: toArrayHit(),
    },
    {
      name: "destructured React hook from default import proves client",
      filename: join(NEXT_APP, "src/app/destructured-hook.tsx"),
      code: 'import React from "react";\nconst { useState } = React;\nexport function Panel({ m }: { m: Map<string, string> }) { const [v] = useState(0); void v; return m.values().toArray(); }',
      errors: toArrayHit(),
    },
    {
      name: "browser-only library import proves client",
      filename: join(NEXT_APP, "src/app/form-helper.ts"),
      code: 'import { useForm } from "react-hook-form";\nexport function f(m: Map<string, string>) { void useForm; return m.values().toArray(); }',
      errors: toArrayHit(),
    },
    {
      name: "unshadowed DOM global proves client",
      filename: join(NEXT_APP, "src/lib/storage.ts"),
      code: "export function f(m: Map<string, string>) { void localStorage; return m.values().toArray(); }",
      errors: toArrayHit(),
    },
    {
      name: "globalThis.document access proves client",
      filename: join(NEXT_APP, "src/lib/dom-global.ts"),
      code: "export function f(m: Map<string, string>) { void globalThis.document.title; return m.values().toArray(); }",
      errors: toArrayHit(),
    },
    {
      name: "components directory in frontend package without directive",
      filename: join(NEXT_APP, "src/components/context-card.tsx"),
      code: "export function Card(m: Map<string, string>) { return m.values().map((v) => v).toArray(); }",
      errors: transformHit("map"),
    },
    {
      name: "hooks directory in frontend package without directive",
      filename: join(NEXT_APP, "src/hooks/use-items.ts"),
      code: "export function useItems(m: Map<string, string>) { return m.values().toArray(); }",
      errors: toArrayHit(),
    },
    {
      name: "singular client directory in frontend package without directive",
      filename: join(NEXT_APP, "src/lib/client/live-poll.ts"),
      code: "export function poll(m: Map<string, string>) { return m.values().toArray(); }",
      errors: toArrayHit(),
    },
    {
      name: "vanilla browser JS file under public directory",
      filename: join(NODE_PKG, "public/chat.js"),
      code: "export function run(m) { return m.values().toArray(); }",
      errors: toArrayHit(),
    },
    {
      name: "pure React SPA package without directive or hook",
      filename: join(PURE_SPA, "src/lib/format.ts"),
      code: "export function list(m: Map<string, number>) { return m.values().toArray(); }",
      errors: toArrayHit(),
    },
    {
      name: "pure Vue SPA package with type-only node import",
      filename: join(VUE_SPA, "src/utils/items.ts"),
      code: 'import type { IncomingMessage } from "node:http";\nexport type Req = IncomingMessage;\nexport function list(m: Map<string, number>) { return m.values().toArray(); }',
      errors: toArrayHit(),
    },
    {
      name: "global Iterator.from with chained helpers reports once",
      filename: join(NEXT_APP, "src/components/global-from.tsx"),
      code: client("export function f(xs: Set<string>) { return Iterator.from(xs).filter((s) => s.length > 0).toArray(); }"),
      errors: fromHit(),
    },
    {
      name: "global Iterator.concat",
      filename: join(NEXT_APP, "src/components/global-concat.tsx"),
      code: client("export function f(a: number[], b: number[]) { return Iterator.concat(a, b).toArray(); }"),
      errors: concatHit(),
    },
    {
      name: "globalThis.Iterator.from and window.Iterator.concat",
      filename: join(NEXT_APP, "src/components/global-this.tsx"),
      code: client("export const a = globalThis.Iterator.from([1]);\nexport const b = window.Iterator.concat([1], [2]);"),
      errors: [...fromHit(), ...concatHit()],
    },
    {
      name: "Iterator.prototype helper via call, apply, and bind",
      filename: join(NEXT_APP, "src/components/proto-call.tsx"),
      code: client("export function f(it: IterableIterator<number>) { const a = Iterator.prototype.toArray.call(it); const b = globalThis.Iterator.prototype.map.apply(it, [(n: number) => n]); const c = Iterator.prototype.find.bind(it); return [a, b, c]; }"),
      errors: [...toArrayHit(), ...transformHit("map"), ...shortCircuitHit("find")],
    },
    {
      name: "destructured and aliased Iterator and Iterator.prototype",
      filename: join(NEXT_APP, "src/components/destructured-iter.tsx"),
      code: client("const { from } = Iterator;\nconst I = Iterator;\nconst { toArray } = Iterator.prototype;\nexport function f(it: IterableIterator<number>) { const a = from([1]); const b = I.concat([1], [2]); const c = toArray.call(it); return [a, b, c]; }"),
      errors: [...fromHit(), ...concatHit(), ...toArrayHit()],
    },
    {
      name: "singular client directory importing pure helper under server/ still reports",
      filename: join(NEXT_APP, "src/lib/client/numbers.ts"),
      code: 'import { fmt } from "@/lib/server/spoken/fmt";\nexport function run(m: Map<string, string>) { void fmt; return m.keys().toArray(); }',
      errors: toArrayHit(),
    },
    {
      name: "use client importing constant under server/ still reports",
      filename: join(NEXT_APP, "src/components/modal.tsx"),
      code: client('import { LABEL } from "@/lib/server/constants";\nexport function run(m: Map<string, string>) { void LABEL; return m.values().toArray(); }'),
      errors: toArrayHit(),
    },
    {
      name: "early-return bare typeof Iterator guard does not silence Iterator.concat or new Iterator",
      filename: join(NEXT_APP, "src/components/early-return-unguarded.tsx"),
      code: client('export function run(a: number[], b: number[]) { if (typeof Iterator === "undefined") return [...a, ...b]; void new Iterator(); return Iterator.concat(a, b); }'),
      errors: [...ctorHit(), ...concatHit()],
    },
    {
      name: "bare typeof Iterator guard does not silence Iterator.concat",
      filename: join(NEXT_APP, "src/components/unguarded-concat.tsx"),
      code: client('export function run(a: number[], b: number[]) { if (typeof Iterator !== "undefined") { return Iterator.concat(a, b); } return [...a, ...b]; }'),
      errors: concatHit(),
    },
    {
      name: "typeof Iterator guard never silences new Iterator or Reflect.construct",
      filename: join(NEXT_APP, "src/components/unguarded-new.tsx"),
      code: client('export function run() { if (typeof Iterator !== "undefined") { const a = new Iterator(); const b = Reflect.construct(Iterator, []); return [a, b]; } return []; }'),
      errors: [...ctorHit(), ...ctorHit()],
    },
    {
      name: "Reflect.apply and Reflect.construct with Iterator and globalThis.Reflect",
      filename: join(NEXT_APP, "src/components/reflect-iter.tsx"),
      code: client("export function f(it: IterableIterator<number>) { const a = Reflect.apply(Iterator.prototype.toArray, it, []); const b = Reflect.construct(Iterator, []); const c = globalThis.Reflect.apply(Iterator.prototype.map, it, [(n: number) => n]); return [a, b, c]; }"),
      errors: [...toArrayHit(), ...ctorHit(), ...transformHit("map")],
    },
    {
      name: "generic sync generator method on local class",
      filename: join(NEXT_APP, "src/components/generic-gen.tsx"),
      code: client("class Box { *items<T>(xs: T[]) { yield* xs; } }\nexport const out = new Box().items([1, 2]).toArray();"),
      errors: toArrayHit(),
    },
    {
      name: "class declaration and expression extending global Iterator",
      filename: join(NEXT_APP, "src/components/extends-iter.tsx"),
      code: client("export class MyIter extends Iterator {}\nexport const OtherIter = class extends globalThis.Iterator {};"),
      errors: [...extendsHit(), ...extendsHit()],
    },
    {
      name: "new Iterator and new globalThis.Iterator",
      filename: join(NEXT_APP, "src/components/new-iter.tsx"),
      code: client("export const a = new Iterator();\nexport const b = new globalThis.Iterator();"),
      errors: [...ctorHit(), ...ctorHit()],
    },
    {
      name: "type-only Iterator declaration does not shadow global Iterator",
      filename: join(NEXT_APP, "src/components/type-iter.tsx"),
      code: client("type Iterator<T> = { next(): T };\nexport type X = Iterator<number>;\nexport const xs = Iterator.from([1, 2]);"),
      errors: fromHit(),
    },
    {
      name: "import type Iterator does not shadow global Iterator",
      filename: join(NEXT_APP, "src/components/import-type-iter.tsx"),
      code: client('import type { Iterator } from "./types";\nexport type X = Iterator;\nexport const xs = Iterator.from([1, 2]);'),
      errors: fromHit(),
    },
    {
      name: "inline import type Iterator does not shadow global Iterator",
      filename: join(NEXT_APP, "src/components/inline-import-type-iter.tsx"),
      code: client('import { type Iterator } from "./types";\nexport type X = Iterator;\nexport const xs = Iterator.from([1, 2]);'),
      errors: fromHit(),
    },
    {
      name: "single-assignment local alias of iterator producer",
      filename: join(NEXT_APP, "src/components/alias.tsx"),
      code: client("export function f(m: Map<string, number>) { const it = m.values(); return it.filter((n) => n > 0).toArray(); }"),
      errors: transformHit("filter"),
    },
    {
      name: "local sync generator function call",
      filename: join(NEXT_APP, "src/components/gen.tsx"),
      code: client("function* nums() { yield 1; yield 2; }\nexport const xs = nums().map((n) => n * 2).toArray();"),
      errors: transformHit("map"),
    },
    {
      name: "local class and object sync generator methods with custom names",
      filename: join(NEXT_APP, "src/components/gen-method.tsx"),
      code: client("class Seq { *stream() { yield 1; } run() { return this.stream().toArray(); } }\nconst obj = { *items() { yield 2; } };\nexport const a = new Seq().stream().toArray();\nexport const b = obj.items().map((n) => n).toArray();"),
      errors: [...toArrayHit(), ...toArrayHit(), ...transformHit("map")],
    },
    {
      name: "local class with generator values method",
      filename: join(NEXT_APP, "src/components/class-gen.tsx"),
      code: client("class Bag { *values() { yield 1; } run() { return this.values().toArray(); } }\nexport const xs = new Bag().values().toArray();"),
      errors: [...toArrayHit(), ...toArrayHit()],
    },
    {
      name: "subclass of Map calling this.values().toArray()",
      filename: join(NEXT_APP, "src/components/sub-map.tsx"),
      code: client("class NamedMap extends Map<string, number> { list() { return this.values().toArray(); } }\nexport const m = new NamedMap();"),
      errors: toArrayHit(),
    },
    {
      name: "optional chaining, TS wrappers, and bracket access",
      filename: join(NEXT_APP, "src/components/opt.tsx"),
      code: client('export function f(m?: Map<string, number>) { const a = m?.values()?.toArray(); const b = (m!.keys() as IterableIterator<string>)["toArray"](); return [a, b]; }'),
      errors: [...toArrayHit(), ...toArrayHit()],
    },
    {
      name: "conditional iterator producer",
      filename: join(NEXT_APP, "src/components/cond.tsx"),
      code: client("export function f(flag: boolean, a: Map<string, number>, b: Set<number>) { return (flag ? a.values() : b.values()).toArray(); }"),
      errors: toArrayHit(),
    },
    {
      name: "use strict before use client in directive prologue",
      filename: join(NEXT_APP, "src/components/strict-client.tsx"),
      code: '"use strict";\n"use client";\nexport function f(m: Map<string, number>) { return m.values().toArray(); }',
      errors: toArrayHit(),
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-browser-iterator-helper"])).resolves.toBeGreaterThan(0);
});
