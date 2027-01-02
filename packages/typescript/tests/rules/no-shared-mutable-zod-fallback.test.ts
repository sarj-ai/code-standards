// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-shared-mutable-zod-fallback.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-shared-mutable-zod-fallback", rule, {
  valid: [
    'import { z } from "zod"; z.array(z.string()).default([]);',
    'import { z } from "zod"; z.array(z.string()).default(["a", "b"]);',
    'import { z } from "zod"; z.object({ a: z.number(), b: z.string() }).default({ a: 1, b: "x" });',
    'import { z } from "zod"; z.map(z.string(), z.number()).default(new Map());',
    'import { z } from "zod"; z.map(z.string(), z.number()).default(new Map([["a", 1]]));',
    'import { z } from "zod"; z.set(z.string()).default(new Set());',
    'import { z } from "zod"; z.set(z.string()).default(new Set(["a", "b"]));',
    'import { z } from "zod"; z.record(z.string(), z.number()).default(Object.create(null));',
    'import { z } from "zod"; z.string().catch("fallback");',
    'import { z } from "zod"; z.number().catch(0);',
    'import { z } from "zod"; z.boolean().catch(false);',
    'import { z } from "zod"; z.string().nullable().catch(null);',
    'import { z } from "zod"; z.array(z.string()).catch(() => []);',
    'import { z } from "zod"; z.object({ items: z.array(z.string()) }).catch(() => ({ items: [] }));',
    'import { z } from "zod"; z.object({ items: z.array(z.string()) }).default(() => ({ items: [] }));',
    'import { z } from "zod"; z.date().default(() => new Date(0));',
    'import { z } from "zod"; z.array(z.string()).prefault([]);',
    'import { z } from "zod"; z.object({ items: z.array(z.string()) }).prefault({ items: [] });',
    'import { z } from "zod"; const shared: string[] = []; z.array(z.string()).default(() => shared);',
    'import { z } from "zod"; const shared = { a: 1 }; z.object({ a: z.number() }).default(shared);',
    'import { z } from "zod"; const shared = ["a"]; z.array(z.string()).catch(() => [...shared]);',
    'import { z } from "zod"; z.array(z.string()).catch(() => { const local: string[] = []; return local; });',
    'import { z } from "zod"; z.object({ items: z.array(z.string()) }).catch(() => ({ ...{ items: [] } }));',
    'import { z } from "zod"; z.object({ items: z.array(z.string()) }).catch(() => { const base = { items: [] }; return { ...base }; });',
    'import { z } from "zod"; const shared: string[] = []; z.array(z.string()).catch(() => structuredClone(shared));',
    'import { z } from "zod"; z.map(z.string(), z.array(z.string())).catch(() => new Map([["k", []]]));',
    'import { z } from "zod"; z.set(z.object({ a: z.number() })).catch(() => new Set([{ a: 1 }]));',
    'import { z } from "zod"; z.array(z.string()).catch(Object.freeze([]));',
    'import { z } from "zod"; z.object({ a: z.number() }).catch(Object.freeze({ a: 1 }));',
    'import { z } from "zod"; const frozen = Object.freeze({ items: Object.freeze([]) }); z.object({ items: z.array(z.string()) }).catch(frozen);',
    'import { z } from "zod"; const frozen = Object.freeze({ items: Object.freeze([]) }); z.object({ items: z.array(z.string()) }).default(frozen);',
    'import { z } from "zod"; const shared: string[] = []; Object.freeze(shared); z.array(z.string()).catch(shared);',
    'import { z } from "zod"; const shared = [{ items: [] }]; Object.freeze(shared[0]); Object.freeze(shared); z.any().catch(shared);',
    'import { z } from "zod"; const shared: string[] = []; opaqueFreeze(shared); z.array(z.string()).catch(shared);',
    'import { z } from "zod"; z.array(z.string()).catch([]).readonly();',
    'import { z } from "zod"; z.readonly(z.array(z.string()).catch([]));',
    'import { z } from "zod"; z.array(z.string()).catch([]).transform((items) => [...items]);',
    'import { z } from "zod"; z.object({ items: z.array(z.string()) }).default({ items: [] }).transform((v) => structuredClone(v));',
    'import { z } from "zod"; z.array(z.string()).catch([]).pipe(z.array(z.string()));',
    'import { z } from "zod"; z.array(z.string()).catch([]).overwrite((items) => [...items]);',
    'import { z } from "zod"; z.array(z.string()).catch([]).parse(rawInput);',
    'import { z } from "zod"; function parseOnce(raw: unknown) { return z.object({ a: z.number() }).catch({ a: 1 }).parse(raw); }',
    'import { z } from "zod"; function parseLocal(raw: unknown) { const local: string[] = []; return z.array(z.string()).catch(local).parse(raw); }',
    'import { z } from "zod"; z.array(z.string()).catch(getFallback());',
    'import { z } from "zod"; z.object({ items: z.array(z.string()) }).default({ ...getDefaults() });',
    'import { z } from "zod"; const base = { items: [] }; z.object({ items: z.string() }).default({ ...base, items: "safe" });',
    'import { z } from "zod"; z.object({ get items() { return []; } }).default({ get items() { return []; } });',
    'import { z } from "zod"; z.array(z.string()).default(Array.from(["a", "b"]));',
    'import { z } from "zod"; z.object({ a: z.number() }).default(Object.fromEntries([["a", 1]]));',
    'import { z } from "zod"; z.object({ a: z.number() }).default(Object.assign({}, { a: 1 }));',
    'import { z } from "zod"; z.array(z.string()).default(structuredClone(["a"]));',
    'import { z } from "zod"; z.string().catch(0 ? [] : "safe");',
    'import { z } from "zod"; z.string().catch("" ? [] : "safe");',
    'import { z } from "zod"; z.string().catch(null ? [] : "safe");',
    'import { z } from "zod"; z.string().catch(undefined ? [] : "safe");',
    'import { z } from "zod"; z.string().catch(NaN ? [] : "safe");',
    'import { z } from "zod"; z.string().catch("ok" || []);',
    'import { z } from "zod"; z.number().catch(0 ?? []);',
    'import { z } from "zod"; const p = Promise.resolve("ok"); z.catch(z.any(), p.catch(() => []));',
    'import { z } from "zod"; const meta = z.string().meta(); meta?.catch?.([]);',
    'import { z } from "zod"; const s = z.string(); s.meta().catch([]);',
    'import { z } from "zod"; z.string().validateAsync("x").catch(() => []);',
    'import { z } from "zod"; const SHARED: string[] = []; Promise.resolve([]).catch(() => SHARED);',
    'import { z } from "zod"; const promise = fetchData(); promise.catch(() => ({ a: 1 }));',
    'import { z } from "zod"; const builder = createCli(); builder.default({ items: [] });',
    'import { z } from "zod/v3"; z.array(z.string()).catch([]);',
    'import { z } from "zod/v3"; z.object({ items: z.array(z.string()) }).default({ items: [] });',
    'import { z } from "./custom-zod.js"; z.array(z.string()).catch([]);',
    'import { z } from "zod"; eval("1"); z.array(z.string()).catch([]);',
    'import { z } from "zod"; const run = Function("return 1"); z.array(z.string()).catch([]);',
    'import { z } from "zod"; z.array = customArray; z.array(z.string()).catch([]);',
    'import { z } from "zod"; const Schema = z.array(z.string()); Object.defineProperty(Schema, "catch", { value: () => Schema }); Schema.catch([]);',
    'import { z } from "zod"; const shared = new Map(); Map = CustomMap; z.map(z.string(), z.number()).catch(shared);',
    'import { z } from "zod"; function run(z: CustomBuilder) { z.array(z.string()).catch([]); }',
    'import { z } from "zod"; let mutable: string[] = []; mutable = ["a"]; z.array(z.string()).catch(mutable);',
    'import { z } from "zod"; const SHARED: string[] = []; request.pipe(z.array(z.string())).catch(() => SHARED);',
    'import { z } from "zod"; const SHARED: string[] = []; z.array(z.string()).apply(toPromise).catch(() => SHARED);',
    'import { z } from "zod"; z.array(z.string()).catch([]).transform((x) => { Object.freeze(x); return x; });',
    'import { z } from "zod"; z.array(z.string()).catch([]).transform((x) => { x = [...x]; return x; });',
    'import { z } from "zod"; z.array(z.string()).catch([]).transform((x) => { const copy = [...x]; return copy; });',
    'import { z } from "zod"; function parseItems(raw: unknown) { const localFallback: string[] = []; return z.array(z.string()).catch(() => localFallback).parse(raw); }',
    'import { z } from "zod"; function makeFresh() { const fresh: string[] = []; return fresh; } function parseItems(raw: unknown) { return z.array(z.string()).catch(makeFresh).parse(raw); }',
    'import { z } from "zod"; const SHARED: string[] = []; const FROZEN = Object.freeze(SHARED); z.array(z.string()).catch(SHARED);',
    'import { z } from "zod"; const SHARED: string[] = []; void Object.freeze(SHARED); z.array(z.string()).catch(SHARED);',
    'import { z } from "zod"; z.instanceof(RegExp).default(Object.freeze(/abc/g));',
    'import { z } from "zod"; z.instanceof(RegExp).default(/abc/g).readonly();',
    'import { z } from "zod"; z.instanceof(Error).default(Object.freeze(new Error("e")));',
    'import { z } from "zod"; z.instanceof(Error).catch(new Error("e")).readonly();',
    'import { z } from "zod"; const FROZEN = Object.freeze({ a: 1 }); z.object({ a: z.number() }).catch(Object.assign(FROZEN));',
    'import { z } from "zod"; z.object({ a: z.number() }).catch(Object.assign(Object.freeze({ a: 1 })));',
    'import { z } from "zod"; const FLAG = true; z.string().catch(FLAG ? "ok" : []);',
    'import { z } from "zod"; const FLAG = "yes"; z.string().catch(FLAG || []);',
    'import { z } from "zod"; const NON_NULL = 0; z.number().catch(NON_NULL ?? []);',
    'import { z } from "zod"; z.string().catch(("a" + "b") ?? []);',
    'import { z } from "zod"; z.string().catch(("a" + "b") ? "ok" : []);',
    'import { z } from "zod"; z.string().catch(false && []);',
    'import { z } from "zod"; const SHARED: string[] = []; z.string().catch(SHARED && "ok");',
    'import { z } from "zod"; const SHARED: string[] = []; z.object({ items: z.string() }).catch(() => Object.assign({ items: SHARED }, { items: "safe" }));',
    'import { z } from "zod"; z.array(z.string()).default(Object.assign([[]], ["safe"]));',
    'import { z } from "zod"; z.array(z.string()).default(Object.assign([[]], { 0: "safe" }));',
    'import { z } from "zod"; function f(cond: boolean) { const arr: string[] = []; if (cond) return null; Object.freeze(arr); return z.array(z.string()).catch(arr); }',
    'import { z } from "zod"; z.instanceof(Error).default(Object.freeze(new Error("e", { cause: "reason" })));',
    'import { z } from "zod"; builder.pipe(z.object({ items: z.array(z.string()) })).default({ items: [] });',
    'import { z } from "zod"; z.string().catch(("a" + 1) ? "ok" : []);',
    'import { z } from "zod"; z.string().catch((true && "ok") ? "ok" : []);',
    'import { z } from "zod"; z.string().catch((null ?? "ok") ? "ok" : []);',
    'import { z } from "zod"; z.string().catch((true ? "ok" : "") ? "ok" : []);',
    'import { z } from "zod"; const SHARED: string[] = []; const out = z.array(z.string()).catch(SHARED).parse(raw);',
    'import { z } from "zod"; z.catch(z.array(z.string()), [], extra);',
    'import { z } from "zod"; const SHARED: string[] = []; opaqueFreeze(SHARED); z.array(z.string()).catch(() => SHARED);',
    'import { z } from "zod"; const SHARED = { items: [] as string[] }; function f(raw: unknown) { return z.object({ items: z.array(z.string()) }).default(() => SHARED).parse(raw); }',
  ],
  invalid: [
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch(structuredClone(Object.freeze([])));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.object({ a: z.number() }).catch(Object.assign({ a: 1 }));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch([]);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.object({ a: z.number() }).catch({ a: 1 });',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.date().catch(new Date(0));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.map(z.string(), z.number()).catch(new Map());',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.set(z.string()).catch(new Set());',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(URL).catch(new URL("https://example.com"));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(URLSearchParams).catch(new URLSearchParams());',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(Uint8Array).catch(new Uint8Array(4));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.record(z.string(), z.number()).catch(Object.create(null));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch(new Array(2));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.object({ a: z.number() }).catch(new Object());',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.object({ a: z.number() }).catch(Object.assign({}, { a: 1 }));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch(structuredClone(["a"]));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod/v4"; z.catch(z.array(z.string()), []);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { array, catch as withFallback, string } from "zod/mini"; withFallback(array(string()), []);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "@hono/zod-openapi"; z.array(z.string()).catch([]);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { default as zDef } from "zod"; zDef.array(zDef.string()).catch([]);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; const Z = z; Z.array(Z.string()).catch([]);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; const { array, string } = z; array(string()).catch([]);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; const LISTS = { tags: z.array(z.string()) }; LISTS.tags.catch([]);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; const makeList = () => z.array(z.string()); makeList().catch([]);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; const EMPTY = [] as const; z.array(z.string()).catch(EMPTY);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; let EMPTY: string[] = []; z.array(z.string()).catch(EMPTY);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; const EMPTY: string[] = []; const A = z.array(z.string()).catch(EMPTY); const B = z.array(z.string()).catch(EMPTY);',
      errors: [{ messageId: "sharedMutableCatch" }, { messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED: string[] = []; if (cond) { Object.freeze(SHARED); } z.array(z.string()).catch(SHARED);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.object({ items: z.array(z.string()) }).catch(Object.freeze({ items: [] }));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.map(z.string(), z.number()).catch(Object.freeze(new Map()));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.map(z.string(), z.number()).catch(new Map()).readonly();',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.object({ a: z.string() })).catch([{ a: "x" }]).readonly();',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch([]).describe("tags").optional();',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch([]).refine((v) => v.length >= 0);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch([]).transform((x) => x);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch([]).overwrite((x) => x);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch([]).array();',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; import { RawSchema } from "./raw.js"; RawSchema.pipe(z.array(z.string())).catch([]);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch(maybe ?? []);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch(0 ? "ok" : []);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED: string[] = []; function run(raw: unknown) { return z.array(z.string()).catch(SHARED).parse(raw); }',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; type F = Function; const S = z.object({ eval: z.string(), items: z.array(z.string()).catch([]) });',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED: string[] = []; z.array(z.string()).catch(() => SHARED);',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED: string[] = []; z.array(z.string()).catch((_ctx) => SHARED);',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED: string[] = []; function make() { return SHARED; } z.array(z.string()).catch(make);',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED: string[] = []; const make = () => SHARED; z.array(z.string()).catch(make);',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED: string[] = []; z.array(z.string()).catch((ctx) => { if (ctx.error) return SHARED; return []; });',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod/v4"; const SHARED = { a: 1 }; z.catch(z.object({ a: z.number() }), () => SHARED);',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED: string[] = []; z.object({ items: z.array(z.string()) }).catch(() => ({ items: SHARED }));',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED: string[] = []; z.map(z.string(), z.array(z.string())).catch(() => new Map([["k", SHARED]]));',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED = { a: 1 }; z.set(z.object({ a: z.number() })).catch(() => new Set([SHARED]));',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod"; z.object({ items: z.array(z.string()) }).default({ items: [] });',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; z.object({ ["__proto__"]: z.array(z.string()) }).default({ ["__proto__"]: [] });',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.object({ id: z.string() })).default([{ id: "1" }]);',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; z.object({ cfg: z.object({ a: z.number() }) }).default({ cfg: { a: 1 } });',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; z.map(z.string(), z.array(z.string())).default(new Map([["k", []]]));',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; z.set(z.object({ a: z.number() })).default(new Set([{ a: 1 }]));',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.object({ a: z.number() })).default(Array.from([{ a: 1 }]));',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; z.record(z.string(), z.array(z.string())).default(Object.fromEntries([["k", []]]));',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; z.object({ items: z.array(z.string()) }).default(Object.assign({}, { items: [] }));',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; z.object({ items: z.array(z.string()) }).default(structuredClone({ items: [] }));',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; const BASE = { items: [] as string[] }; z.object({ items: z.array(z.string()) }).default({ ...BASE });',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; const DEFAULTS = { items: [] as string[] }; const Base = z.object({ items: z.array(z.string()) }); Base.default(DEFAULTS);',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; const DEFAULTS = { items: [] as string[] }; function run(raw: unknown) { return z.object({ items: z.array(z.string()) }).default(DEFAULTS).parse(raw); }',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { _default, array, object, string } from "zod/mini"; _default(object({ items: array(string()) }), { items: [] });',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; z.object({ items: z.array(z.string()) }).default({ items: [] }).meta({ id: "cfg" }).readonly();',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; z.date().default(new Date(0));',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; const EPOCH = new Date(0); z.date().default(EPOCH);',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(URL).default(new URL("https://example.com"));',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(URLSearchParams).default(new URLSearchParams("a=1"));',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(Uint8Array).default(new Uint8Array(4));',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(Uint8Array).default(Uint8Array.from([1, 2]));',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(RegExp).default(/abc/g);',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(RegExp).default(new RegExp("abc", "g"));',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(Headers).default(new Headers());',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(FormData).default(new FormData());',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(Error).default(new Error("default"));',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; z.date().default(new Date(0)).readonly();',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; const ItemSchema = z.object({ id: z.string() }); const Parent = z.object({ item: ItemSchema, list: ItemSchema.array().catch([]) });',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; const Parent = z.object({ tags: z.array(z.string()) }); const Tags = Parent.shape.tags.catch([]);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; function handle(e: unknown) { return e instanceof z.ZodError; } export const S = z.array(z.string()).catch([]);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; import { RulesSchema } from "./rules.js"; export const ConfigSchema = z.object({ mappings: RulesSchema.default({ rules: [] }) });',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; import { TagsSchema } from "./tags.js"; export const WrapperSchema = z.array(TagsSchema.catch([]));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; import { TagsSchema } from "./tags.js"; export const Extended = z.object({ id: z.string() }).extend({ tags: TagsSchema.catch([]).optional() });',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; import { A, B } from "./schemas.js"; export const Choice = z.union([A.catch([]), B]);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; import { ExtraSchema } from "./extra.js"; export const Open = z.object({ id: z.string() }).catchall(ExtraSchema.catch([]));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch([]).transform((x, _ctx) => x);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; function f(cond: boolean) { const SHARED: string[] = []; if (cond) return z.array(z.string()).catch(SHARED); Object.freeze(SHARED); return z.array(z.string()); }',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.any()).default(Object.assign([], { 0: [] }));',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; z.array(z.string()).catch(cond && []);',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED: string[] = []; z.object({ items: z.array(z.string()) }).catch(() => Object.assign({}, { items: SHARED }));',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED: string[] = []; z.array(z.array(z.string())).catch(() => Array.from([SHARED]));',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED: string[] = []; z.record(z.string(), z.array(z.string())).catch(() => Object.fromEntries([["k", SHARED]]));',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod"; const SHARED = { a: 1 }; z.object({ a: z.number() }).catch(() => Object.assign(SHARED));',
      errors: [{ messageId: "sharedMutableCatchFactory" }],
    },
    {
      code: 'import { z } from "zod"; import { TargetSchema } from "./target.js"; export const S = z.preprocess((v) => v, TargetSchema.catch([]));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; import { NodeSchema } from "./node.js"; export const S = z.lazy(() => NodeSchema.catch([]));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; import { RestSchema } from "./rest.js"; export const S = z.tuple([z.string()], RestSchema.catch([]));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; import { OutSchema } from "./out.js"; export const S = z.codec(z.string(), OutSchema.catch([]), { decode: (v) => [v], encode: (v) => v.join() });',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; import { AltSchema } from "./alt.js"; export const S = z.string().or(AltSchema.catch([]));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; import { ExtraSchema } from "./extra.js"; export const S = z.object({ a: z.string() }).and(ExtraSchema.catch({}));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; import { ExtraSchema } from "./extra.js"; export const S = z.object({ a: z.string() }).merge(ExtraSchema.catch({}));',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; const { coerce: { date } } = z; date().default(new Date(0));',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; const coerceDate = z.coerce.date; coerceDate().default(new Date(0));',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; const BASE = { items: [] as string[] }; z.object({ items: z.array(z.string()) }).default(Object.assign({}, BASE));',
      errors: [{ messageId: "sharedMutableDefaultNested" }],
    },
    {
      code: 'import { z } from "zod"; function f() { const arr: string[] = []; const s = z.array(z.string()).catch(arr); s.parse(1); Object.freeze(arr); return s; }',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; function f(cond: boolean) { const arr: string[] = []; if (cond) return z.array(z.string()).catch(arr); const alias = arr; Object.freeze(alias); return z.array(z.string()); }',
      errors: [{ messageId: "sharedMutableCatch" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(AggregateError).default(Object.freeze(new AggregateError([new Error("a")], "msg")));',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(Error).default(Object.freeze(new Error("e", { cause: [] })));',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
    {
      code: 'import { z } from "zod"; z.instanceof(Error).default(new Error("e", { cause: { a: 1 } })).readonly();',
      errors: [{ messageId: "sharedMutableDefaultUncloned" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-shared-mutable-zod-fallback"])).resolves.toBeGreaterThan(0);
});
