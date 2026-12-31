// vitest: shared-module-graph
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import rule from "../../src/rules/no-duplicate-module-function.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "no-duplicate-module-function-"));
const at = (path: string): string => join(root, path);

const BODY = "(cents: number, currency: string) {\n  const amount = (cents / 100).toFixed(2);\n  return `${amount} ${currency.toUpperCase()}`;\n}\n";
const uses = (name: string, reads: string): string => `function ${name}(id: string) {\n  const key = id.trim().toLowerCase();\n  return ${reads}(key, id.length);\n}\n`;

interface Pair {
  readonly title: string;
  readonly owner: string;
  readonly copy: string;
  readonly folder?: string;
  readonly ownerPath?: string;
  readonly copyPath?: string;
  readonly onDisk?: boolean;
  readonly packages?: readonly string[];
}

const copies: readonly Pair[] = [
  { title: "neither exported", owner: `function neither${BODY}`, copy: `function neither${BODY}` },
  { title: "exported elsewhere", owner: `export function owned${BODY}`, copy: `function owned${BODY}` },
  { title: "both exported", owner: `export function both${BODY}`, copy: `export function both${BODY}` },
  { title: "exported as default", owner: `export default function defaulted${BODY}`, copy: `function defaulted${BODY}` },
  { title: "arrow", owner: "export const arrow = (a: number, b: number) => Math.max(0, Math.min(a * 2, b * 3));", copy: "const arrow = (a: number, b: number) => Math.max(0, Math.min(a * 2, b * 3));" },
  { title: "function expression", owner: `export const expressed = function ${BODY}`, copy: `const expressed = function ${BODY}` },
  {
    title: "formatting and comments",
    owner: "export function spaced(a: string) {\n  // first\n  const parts = [a, 'x', a.trim()];\n  return parts.join(',').at(0);\n}",
    copy: 'function spaced(a: string) { const parts = [\n  a,\n  "x",\n  a.trim(),\n]; /* second */ return parts.join(",").at(0); }',
  },
  {
    title: "component with other indentation",
    owner: "export function Hint({ text }: { text: string }) {\n  return (\n    <p>\n      Read\n      <b id={text.trim()} title='x'>{text}</b>\n    </p>\n  );\n}",
    copy: "function Hint({ text }: { text: string }) {\n  return (\n        <p>\n          Read\n          <b id={text.trim()} title='x'>{text}</b>\n        </p>\n  );\n}",
  },
  { title: "entity in an attribute", owner: 'export function Entity({ id }: { id: string }) {\n  return <a title="a &amp; b" href={id.trim().toLowerCase()}>x</a>;\n}', copy: 'function Entity({ id }: { id: string }) {\n  return <a title="a &amp; b" href={id.trim().toLowerCase()}>x</a>;\n}' },
  { title: "same package import", owner: `import { hash } from 'lib';\nexport ${uses("packaged", "hash")}`, copy: `import { hash } from 'lib';\n${uses("packaged", "hash")}` },
  { title: "same file by two relative paths", owner: `import { hash } from '../shared/hash';\nexport ${uses("relative", "hash")}`, copy: `import { hash } from '../../shared/hash';\n${uses("relative", "hash")}`, copyPath: "src/deep/er/relative.ts" },
  { title: "same file by alias", owner: `import { hash } from '../shared/hash';\nexport ${uses("aliased", "hash")}`, copy: `import { hash } from '@/shared/hash';\n${uses("aliased", "hash")}` },
  { title: "imports what the owner declares", owner: `export const mix = (a: string, n: number) => a + n;\nexport ${uses("borrowing", "mix")}`, copy: `import { mix } from './owner-borrowing';\n${uses("borrowing", "mix")}`, ownerPath: "src/borrowing/owner-borrowing.ts", copyPath: "src/borrowing/copy.ts" },
  { title: "equal helper", owner: `function mix(a: string, n: number) { return a + n; }\nexport ${uses("helped", "mix")}`, copy: `function mix(a: string, n: number) { return a + n; }\n${uses("helped", "mix")}` },
  { title: "equal constant", owner: `const TABLE = new Map([['a', 1]]);\nexport ${uses("tabled", "TABLE.get")}`, copy: `const TABLE = new Map([['a', 1]]);\n${uses("tabled", "TABLE.get")}` },
  { title: "recursion", owner: `export ${uses("recursive", "recursive")}`, copy: uses("recursive", "recursive") },
  { title: "local name that another module also declares", owner: `const key = 1;\nexport ${uses("shadowing", "String")}`, copy: uses("shadowing", "String") },
  { title: "parameter that another module also declares", owner: `const id = 1;\nexport ${uses("parametric", "String")}`, copy: uses("parametric", "String") },
  { title: "property that another module also declares", owner: `const length = 1;\nconst trim = 2;\nexport ${uses("propertied", "String")}`, copy: uses("propertied", "String") },
  { title: "environment", owner: "export function mode(name: string) { return [name, import.meta.env.MODE, name.trim(), name.length].join('/'); }", copy: "function mode(name: string) { return [name, import.meta.env.MODE, name.trim(), name.length].join('/'); }" },
  { title: "16 nodes", owner: "export function barely(a: string) { return a.trim().slice(1).at(0) ?? a; }", copy: "function barely(a: string) { return a.trim().slice(1).at(0) ?? a; }" },
  { title: "angle assertion", owner: "export function asserted(rows: unknown, from: number) { return (<string[]>rows).slice(from, from + 1).toReversed().at(0); }", copy: "function asserted(rows: unknown, from: number) { return (<string[]>rows).slice(from, from + 1).toReversed().at(0); }", copyPath: "src/asserted-copy.ts", ownerPath: "src/asserted-owner.ts" },
  { title: "helper in an app folder without Next", owner: `export function helper${BODY}`, copy: `function helper${BODY}`, copyPath: "app/orders/helper.ts" },
  { title: "helper beside a route handler", owner: `function parseTotal${BODY}`, copy: `function parseTotal${BODY}`, folder: "next", ownerPath: "app/a/route.ts", copyPath: "app/b/route.ts" },
  { title: "other parameter and local names", owner: `export function renamedLocals${BODY}`, copy: "function renamedLocals(price: number, unit: string) {\n  const shown = (price / 100).toFixed(2);\n  return `${shown} ${unit.toUpperCase()}`;\n}" },
  { title: "other annotations", owner: `export function annotated${BODY}`, copy: "function annotated(cents, currency): string {\n  const amount: string = (cents / 100).toFixed(2) as string;\n  return `${amount!} ${currency.toUpperCase()}`;\n}" },
  { title: "declaration and arrow", owner: `export function formed${BODY}`, copy: `const formed = ${BODY.replace(") {", ") => {")}` },
  { title: "returned and direct expression", owner: "export function wrapped(rows: string[]) { return rows.filter(Boolean).map((row) => row.trim()).join(', ').slice(0, 9); }", copy: "const wrapped = (rows: string[]) => rows.filter(Boolean).map((row) => { return row.trim(); }).join(', ').slice(0, 9);" },
  { title: "generic arrow", owner: "export const firstOf = <T,>(rows: readonly T[], from: number): T | undefined => rows.slice(from, from + 1).toReversed().at(0);", copy: "const firstOf = <T,>(rows: readonly T[], from: number): T | undefined => rows.slice(from, from + 1).toReversed().at(0);" },
  { title: "renamed key keeps its property", owner: "export function keyed(row: { id: string }) { const { id } = row; return [id, id.trim(), id.length].join('/'); }", copy: "function keyed(row: { id: string }) { const { id: own } = row; return [own, own.trim(), own.length].join('/'); }" },
  { title: "constant set", owner: `const KNOWN = new Set(['a', 'b']);\nexport ${uses("known", "KNOWN.has")}`, copy: `const KNOWN = new Set(["a", "b"]);\n${uses("known", "KNOWN.has")}` },
  { title: "constant list and its entries", owner: `const RATES = { a: 60 * 1000, b: -1 };\nexport const all = Object.entries(RATES);\nexport ${uses("rated", "RATES.a")}`, copy: `const RATES = { a: 60 * 1000, b: -1 } as const;\n${uses("rated", "RATES.a")}` },
  { title: "Intl format", owner: `const NUMBER = new Intl.NumberFormat('en');\nregister(NUMBER);\nexport ${uses("counted", "NUMBER.format")}`, copy: `const NUMBER = new Intl.NumberFormat('en');\n${uses("counted", "NUMBER.format")}` },
  { title: "two modules that import each other", owner: `import { total } from '../copy/module';\nexport const tax = total;\nexport function circular${BODY}`, copy: `import { tax } from '../owner/module';\nexport const total = tax;\nfunction circular${BODY}` },
  { title: "constant pattern", owner: `const WORD = /\\w+/u;\nexport ${uses("worded", "WORD.test")}`, copy: `const WORD = /\\w+/u;\n${uses("worded", "WORD.test")}` },
  { title: "constant template", owner: `const N = 2;\nconst LABEL = \`v${"${N}"}\`;\nexport ${uses("labelled", "LABEL.concat")}`, copy: `const N = 2;\nconst LABEL = \`v${"${N}"}\`;\n${uses("labelled", "LABEL.concat")}` },
  { title: "set of letters", owner: `const VOWELS = new Set('aeiou');\nexport ${uses("voiced", "VOWELS.has")}`, copy: `const VOWELS = new Set('aeiou');\n${uses("voiced", "VOWELS.has")}` },
  { title: "Intl options", owner: `const NUMBER = new Intl.NumberFormat('en', { style: 'percent' });\nexport ${uses("optioned", "NUMBER.format")}`, copy: `const NUMBER = new Intl.NumberFormat('en', { style: 'percent' });\n${uses("optioned", "NUMBER.format")}` },
  { title: "Zod schema", owner: `import { z } from 'zod';\nconst Key = z.string().min(1);\nexport ${uses("parsed", "Key.parse")}`, copy: `import { z } from 'zod';\nconst Key = z.string().min(1);\n${uses("parsed", "Key.parse")}` },
  { title: "owner is a client module", owner: `'use client';\nexport function onClient${BODY}`, copy: `function onClient${BODY}` },
  { title: "owner is an action module", owner: `'use server';\nexport async function onServer${BODY}`, copy: `async function onServer${BODY}` },
  { title: "owner is server-only", owner: `import 'server-only';\nexport function guarded${BODY}`, copy: `function guarded${BODY}` },
  { title: "owner is in a route file", owner: `export function routed${BODY}`, copy: `function routed${BODY}`, folder: "next", ownerPath: "app/g/route.ts", copyPath: "lib/routed.ts" },
  { title: "reads of a constant", owner: `const RATES = { a: 1 } as const;\nexport const more = { ...RATES };\nexport const has = 'a' in RATES;\nexport type Key = keyof typeof RATES;\nother.RATES();\nexport { RATES };\nexport ${uses("reading", "RATES.a.toFixed")}`, copy: `const RATES = { a: 1 } as const;\n${uses("reading", "RATES.a.toFixed")}` },
  { title: "loop over a constant", owner: `const ROWS = [1, 2];\nfor (const row of ROWS) row.toFixed();\nexport ${uses("looping", "ROWS.at")}`, copy: `const ROWS = [1, 2];\n${uses("looping", "ROWS.at")}` },
  { title: "copy declares what the owner imports", owner: `import { mix } from './copy';\nexport ${uses("lending", "mix")}`, copy: `export const mix = (a: string, n: number) => a + n;\n${uses("lending", "mix")}`, ownerPath: "src/lending/owner.ts", copyPath: "src/lending/copy.ts", onDisk: true },
  { title: "other types of a destructured parameter and inside the body", owner: "export function unpacked({ id, name }: Row) { type Part = string; const parts: Part[] = [id, name, id.trim(), name.trim()]; return parts.join('/'); }", copy: "function unpacked({ id, name }: Entry) { const parts = [id, name, id.trim(), name.trim()]; return parts.join('/'); }" },
  { title: "element named like a constant", owner: "const b = 1;\nexport function Bold({ text }: Props) { return <p title={text.trim()} lang='en'><b>{text.toUpperCase()}</b></p>; }", copy: "function Bold({ text }: Props) { return <p title={text.trim()} lang='en'>\n  <b>{text.toUpperCase()}</b>\n</p>; }" },
  { title: "names declared in a switch", owner: "export function chosen(kind: string) { switch (kind) { case 'a': const first = kind.trim(); return first + first.length; default: return kind.length; } }", copy: "function chosen(kind: string) { switch (kind) { case 'a': const start = kind.trim(); return start + start.length; default: return kind.length; } }" },
  ...[
    ["loop", "for (let NAME = 0; NAME < 9; NAME++) put(NAME, id);"],
    ["for-of", "for (const NAME of id.split('')) put(NAME, id);"],
    ["for-in", "for (const NAME in rows) put(rows[NAME], id);"],
    ["catch", "try { put(id); } catch (NAME) { put(NAME, id); }"],
    ["default", "const walk = (NAME = 1) => put(NAME, id); walk(); walk(2);"],
    ["rest", "const walk = (...NAME: string[]) => put(NAME, id); walk(); walk(id);"],
    ["list pattern", "const [NAME] = id.split(''); put(NAME, id); put(id); put();"],
    ["block", "{ const NAME = id.trim(); put(NAME, id); } put(id); put();"],
    ["nested function", "function NAME() { put(id); } NAME(); put(NAME, id); put();"],
    ["nested class", "class NAME { read() { return id; } } put(new NAME(), id); put();"],
  ].map(([title = "", body = ""]): Pair => {
    const source = (name: string): string => `function scoped(id: string, rows: Rows) { ${body.replaceAll("NAME", name)} put(id, 1, 2); }`;
    return { title: `other name in ${title}`, owner: `export ${source("first")}`, copy: source("second") };
  }),
];

const nearMisses: readonly Pair[] = [
  { title: "only exported copy", owner: `function lone${BODY}`, copy: `export function lone${BODY}` },
  { title: "another literal", owner: `export function literal${BODY}`, copy: `function literal${BODY.replace("100", "1000")}` },
  { title: "another string", owner: "export function text(a: string) { return [a, 'a b', a.trim(), a.length].join(','); }", copy: "function text(a: string) { return [a, 'ab', a.trim(), a.length].join(','); }" },
  { title: "another name", owner: `export function formatCents${BODY}`, copy: `function formatPrice${BODY}` },
  { title: "another package import", owner: `import { hash } from 'lib-a';\nexport ${uses("imported", "hash")}`, copy: `import { hash } from 'lib-b';\n${uses("imported", "hash")}` },
  { title: "another imported name", owner: `import { hash } from 'lib';\nexport ${uses("renamed", "hash")}`, copy: `import { fastHash as hash } from 'lib';\n${uses("renamed", "hash")}` },
  { title: "same specifier, another file", owner: `import { hash } from './hash';\nexport ${uses("nearby", "hash")}`, copy: `import { hash } from './hash';\n${uses("nearby", "hash")}`, copyPath: "src/deep/nearby.ts" },
  { title: "import against a global", owner: `export ${uses("fetching", "fetch")}`, copy: `import { fetch } from 'lib';\n${uses("fetching", "fetch")}` },
  { title: "another constant", owner: `const PREFIX = ['a'];\nexport ${uses("prefixed", "PREFIX.at")}`, copy: `const PREFIX = ['b'];\n${uses("prefixed", "PREFIX.at")}` },
  { title: "helper that reads another constant", owner: `const N = 1;\nconst mix = (a: string) => a + N;\nexport ${uses("indirect", "mix")}`, copy: `const N = 2;\nconst mix = (a: string) => a + N;\n${uses("indirect", "mix")}` },
  { title: "another component", owner: "const Mark = () => <i />;\nexport function Marked({ text }: { text: string }) { return <p title={text.trim()}><Mark />{text.length}</p>; }", copy: "const Mark = () => <b />;\nfunction Marked({ text }: { text: string }) { return <p title={text.trim()}><Mark />{text.length}</p>; }" },
  { title: "module counter", owner: `let next = (key: string, n: number) => key + n;\nexport ${uses("counted", "next")}`, copy: `let next = (key: string, n: number) => key + n;\n${uses("counted", "next")}` },
  { title: "module cache", owner: `const cache = new Map<string, number>();\nexport ${uses("cached", "cache.set")}`, copy: `const cache = new Map<string, number>();\n${uses("cached", "cache.set")}` },
  { title: "module state object", owner: `const state = { open: false, read: String };\nexport const close = () => { state.open = false; };\nexport ${uses("stateful", "state.read")}`, copy: `const state = { open: false, read: String };\nconst close = () => { state.open = false; };\n${uses("stateful", "state.read")}` },
  { title: "module instance", owner: `const bus = new Emitter();\nexport ${uses("emitting", "bus.emit")}`, copy: `const bus = new Emitter();\n${uses("emitting", "bus.emit")}` },
  { title: "React context", owner: `import { createContext, use } from 'react';\nconst Context = createContext(null);\nexport function usePanel() { const panel = use(Context); if (panel === null) throw new Error('No panel'); return panel; }`, copy: `import { createContext, use } from 'react';\nconst Context = createContext(null);\nfunction usePanel() { const panel = use(Context); if (panel === null) throw new Error('No panel'); return panel; }` },
  { title: "receiver", owner: "export function received(this: Date, a: number) { return [this.getTime() + a, a * 2, a * 3].join(','); }", copy: "function received(this: Date, a: number) { return [this.getTime() + a, a * 2, a * 3].join(','); }" },
  { title: "own location", owner: "export function located(name: string) { return new URL(name.trim().toLowerCase(), import.meta.url).toString(); }", copy: "function located(name: string) { return new URL(name.trim().toLowerCase(), import.meta.url).toString(); }" },
  { title: "relative dynamic import", owner: "export async function loaded(name: string) { const { read } = await import('./table'); return read(name.trim(), name.length); }", copy: "async function loaded(name: string) { const { read } = await import('./table'); return read(name.trim(), name.length); }", copyPath: "src/deep/loaded.ts" },
  { title: "overloads", owner: "export function many(a: string): string;\nexport function many(a: number): string;\nexport function many(a: unknown) { return [a, String(a), typeof a, a === null].join(','); }", copy: "function many(a: string): string;\nfunction many(a: number): string;\nfunction many(a: unknown) { return [a, String(a), typeof a, a === null].join(','); }" },
  { title: "nested function", owner: `export function nested${BODY}`, copy: `export const wrap = () => { function nested${BODY} return nested; };` },
  { title: "test file", owner: `export function tested${BODY}`, copy: `function tested${BODY}`, copyPath: "src/tested.test.ts" },
  { title: "owner is a test", owner: `export function helperOfTest${BODY}`, copy: `function helperOfTest${BODY}`, ownerPath: "src/helper.test.ts" },
  { title: "story", owner: `export function told${BODY}`, copy: `function told${BODY}`, copyPath: "src/told.stories.tsx" },
  { title: "owner is a story", owner: `export function toldOwner${BODY}`, copy: `function toldOwner${BODY}`, ownerPath: "src/told-owner.stories.tsx" },
  { title: "owner is generated", owner: `// @generated\nexport function made${BODY}`, copy: `function made${BODY}` },
  { title: "copy is generated", owner: `export function madeHere${BODY}`, copy: `// @generated\nfunction madeHere${BODY}` },
  { title: "route handlers", owner: `export async function GET${BODY}`, copy: `export async function GET${BODY}`, folder: "next", ownerPath: "app/c/route.ts", copyPath: "app/d/route.ts" },
  { title: "pages", owner: `export default function Page${BODY}`, copy: `export default function Page${BODY}`, folder: "next", ownerPath: "app/c/page.tsx", copyPath: "app/d/page.tsx" },
  { title: "page metadata", owner: `export function generateMetadata${BODY}`, copy: `export function generateMetadata${BODY}`, folder: "next", ownerPath: "app/e/page.tsx", copyPath: "app/f/page.tsx" },
  { title: "another package", owner: `export function split${BODY}`, copy: `function split${BODY}`, ownerPath: "packages/one/src/split.ts", copyPath: "packages/two/src/split.ts", packages: ["packages/one", "packages/two"] },
  { title: "nested package", owner: `export function inner${BODY}`, copy: `function inner${BODY}`, ownerPath: "packages/one/src/inner.ts", packages: ["packages/one"] },
  { title: "listed export", owner: `function listed${BODY}`, copy: `function listed${BODY}export { listed };` },
  { title: "15 nodes", owner: "export function short(a: string) { return !a.trim().slice(1).at(0); }", copy: "function short(a: string) { return !a.trim().slice(1).at(0); }" },
  { title: "record guard", owner: "export function isRecord(value: unknown): value is Record<string, unknown> { return typeof value === 'object' && value !== null; }", copy: "function isRecord(value: unknown): value is Record<string, unknown> { return typeof value === 'object' && value !== null; }" },
  { title: "swapped parameters", owner: "export function swapped(a: number, b: number) { return [a - b, a * 2, b * 3, a / b].join(','); }", copy: "function swapped(b: number, a: number) { return [a - b, a * 2, b * 3, a / b].join(','); }" },
  { title: "optional call", owner: "export function called(a: Row) { return [a.read(), a.id, a.name, a.size].join(','); }", copy: "function called(a: Row) { return [a?.read(), a.id, a.name, a.size].join(','); }" },
  { title: "async", owner: `export async function later${BODY}`, copy: `function later${BODY}` },
  { title: "return on its own line", owner: "export function broken(a: number, b: number) { if (a > b) { return\n a + b * 2 - b / 3 + a; } return a - b; }", copy: "function broken(a: number, b: number) { if (a > b) { return a + b * 2 - b / 3 + a; } return a - b; }" },
  { title: "arguments", owner: "export function counted(a: number) { return [arguments.length, a, a * 2, a * 3].join(','); }", copy: "function counted(a: number) { return [arguments.length, a, a * 2, a * 3].join(','); }" },
  { title: "listeners", owner: "const listeners = new Set<() => void>();\nexport function subscribe(run: () => void) { listeners.add(run); return () => { listeners.delete(run); listeners.size.toFixed(); }; }", copy: "const listeners = new Set<() => void>();\nfunction subscribe(run: () => void) { listeners.add(run); return () => { listeners.delete(run); listeners.size.toFixed(); }; }" },
  ...[
    ["assigned state", "const state = { user: '' };\nObject.assign(state, { user: 'a' });", "state.user.concat"],
    ["written state", "const state = { user: '' };\nstate.user = 'a';", "state.user.concat"],
    ["counted state", "const state = { n: 1 };\nstate.n++;", "state.n.toFixed"],
    ["deleted state", "const state = { n: 1 };\ndelete state.n;", "state.n.toFixed"],
    ["state changed by a loop", "const state = { n: 1 };\nfor (state.n of [1]);", "state.n.toFixed"],
    ["nested list", "const state = { rows: ['a'] };\nstate.rows.push('b');", "state.rows.at"],
    ["list inside an object", "const state = { queue: ['a'] };\nconst push = () => { const queue = state.queue; queue.push('b'); };", "state.queue.at"],
    ["objects in a list", "const rows = [{ n: 1 }];\nfor (const row of rows) row.n += 1;", "rows.at"],
    ["lists in a map", "const groups = new Map([['a', ['b']]]);\ngroups.get('a')?.push('c');", "groups.get"],
    ["lists in a set", "const groups = new Set([['a']]);\nfor (const group of groups) group.push('b');", "groups.has"],
    ["change through a computed name", "const seen = new Set(['a']);\nseen['add']('b');", "seen.has"],
    ["exported object", "export const flags = { rtl: 'a' };", "flags.rtl.concat"],
    ["object with an exported alias", "const flags = { rtl: 'a' };\nexport { flags as settings };", "flags.rtl.concat"],
    ["exported object of an asserted type", "export const flags = { rtl: 'a' } as Flags;", "flags.rtl.concat"],
    ["global pattern", "const WORD = /\\w+/g;", "WORD.test"],
    ["sticky pattern", "const WORD = /\\w+/y;", "WORD.test"],
    ["value read at load in a template", "const START = `${Date.now()}`;", "START.concat"],
    ["value read at load behind an operator", "const START = -Date.now();", "START.toFixed"],
    ["value read at load in a sum", "const START = Date.now() + 1;", "START.toFixed"],
    ["value read at load as a key", "const KEYS = { [Date.now()]: 'a' };", "KEYS.a.concat"],
    ["value read at load by a format", "const NUMBER = new Intl.NumberFormat(readLocale());", "NUMBER.format"],
    ["passed on", "const cache = new Map([['a', 1]]);\nput(cache);", "cache.get"],
    ["store", "import { createStore } from 'zustand/vanilla';\nconst store = createStore({ open: false });", "store.setState"],
    ["counter in a closure", "const nextId = (() => { let n = 0; return () => ++n; })();", "nextId"],
    ["symbol", "const MISSING = Symbol('missing');", "[MISSING].at"],
    ["list of instances", "const all = [new Store()];", "all.at"],
    ["object with a method", "const all = { at: () => new Store() };", "all.at"],
    ["class", "class LimitError extends Error {}", "new LimitError"],
    ["enum", "enum Side { Left }", "Side.Left.toFixed"],
    ["destructured", "const { read } = globalThis;", "read"],
  ].map(([title = "", setup = "", reads = ""]): Pair => ({ title, owner: `${setup}\nexport ${uses("stateful", reads)}`, copy: `${setup}\n${uses("stateful", reads)}` })),
  { title: "permission checks under two names", owner: "export function canAddModels(user: User) { return user.isStaff && user.roles.includes('admin') && !user.suspended && user.verified; }", copy: "export function canImportCalls(user: User) { return user.isStaff && user.roles.includes('admin') && !user.suspended && user.verified; }" },
  { title: "layouts", owner: "export default function Layout({ children }) { return <main className='p-4'><section><div><p>{children}</p></div></section></main>; }", copy: "export default function Layout({ children }) { return <main className='p-4'><section><div><p>{children}</p></div></section></main>; }", folder: "next", ownerPath: "app/h/layout.tsx", copyPath: "app/i/layout.tsx" },
  { title: "error files", owner: `export default function Failed${BODY}`, copy: `export default function Failed${BODY}`, folder: "next", ownerPath: "app/h/error.tsx", copyPath: "app/i/error.tsx" },
  { title: "static parameters", owner: `export function generateStaticParams${BODY}`, copy: `export function generateStaticParams${BODY}`, folder: "next", ownerPath: "app/h/[id]/page.tsx", copyPath: "app/i/[id]/page.tsx" },
  ...[
    ["operator", "a + b", "a - b"],
    ["prefix and postfix", "a++", "++a"],
    ["computed member", "rows[a]", "rows.a"],
    ["regular expression", "/x/u.test(b)", "/y/u.test(b)"],
    ["optional chain at another link", "rows?.a.b", "rows.a?.b"],
  ].map(([title = "", ours = "", theirs = ""]): Pair => {
    const body = (part: string): string => `function varied(rows: Rows, a: number, b: string) { return [${part}, a * 2, a * 3, b.trim(), rows.length].join(','); }`;
    return { title, owner: `export ${body(ours)}`, copy: body(theirs) };
  }),
  ...["__dirname", "__filename", "require('./a')"].map((read): Pair => {
    const body = `function placed(a: number) { return [${read}, a, a * 2, a * 3, a * 4].join(','); }`;
    return { title: read, owner: `export ${body}`, copy: body };
  }),
  { title: "generator", owner: `export function* yielded${BODY}`, copy: `function yielded${BODY}` },
  { title: "skipped element", owner: "export function second(rows: string[]) { const [, row = ''] = rows; return [row, row.trim(), row.length].join('/'); }", copy: "function second(rows: string[]) { const [row = ''] = rows; return [row, row.trim(), row.length].join('/'); }" },
  { title: "another namespace behind an element", owner: "import { motion } from 'lib-a';\nexport function Fade({ text }: Props) { return <motion.div title={text.trim()} lang='en'>{text.toUpperCase()}</motion.div>; }", copy: "import { motion } from 'lib-b';\nfunction Fade({ text }: Props) { return <motion.div title={text.trim()} lang='en'>{text.toUpperCase()}</motion.div>; }" },
  { title: "15 nodes of elements", owner: "export function Tiny({ text }: Props) { return <p><b><i>{text}{text}</i></b></p>; }", copy: "function Tiny({ text }: Props) { return <p><b><i>{text}{text}</i></b></p>; }" },
  { title: "default against namespace import", owner: `import hash from 'lib';\nexport ${uses("spacing", "hash")}`, copy: `import * as hash from 'lib';\n${uses("spacing", "hash")}` },
  { title: "imports something else from the owner", owner: `export const other = Number;\nexport const mix = (a: string, n: number) => a + n;\nexport ${uses("mixing", "mix")}`, copy: `import { other as mix } from './owner';\n${uses("mixing", "mix")}`, ownerPath: "src/owner.ts", copyPath: "src/copy.ts" },
  { title: "imports the same name from a third module", owner: `export const mix = (a: string, n: number) => a + n;\nexport ${uses("mixing", "mix")}`, copy: `import { mix } from './third';\n${uses("mixing", "mix")}`, ownerPath: "src/owner.ts", copyPath: "src/copy.ts" },
  { title: "constant changed by the owner", owner: `const ROWS = [1];\n(ROWS as number[]).push(2);\nexport ${uses("halved", "ROWS.at")}`, copy: `const ROWS = [1];\n${uses("halved", "ROWS.at")}` },
  { title: "constant changed behind a non-null assertion", owner: `const ROWS = [1];\nROWS[0]! += 1;\nexport ${uses("altered", "ROWS.at")}`, copy: `const ROWS = [1];\nROWS[0]! += 1;\n${uses("altered", "ROWS.at")}` },
  { title: "constant changed behind a cast", owner: `const ROWS = [1];\n(ROWS[0] as number) = 2;\nexport ${uses("altered", "ROWS.at")}`, copy: `const ROWS = [1];\n(ROWS[0] as number) = 2;\n${uses("altered", "ROWS.at")}` },
  { title: "constant changed by an increment behind an assertion", owner: `const ROWS = [1];\nROWS[0]!++;\nexport ${uses("altered", "ROWS.at")}`, copy: `const ROWS = [1];\nROWS[0]!++;\n${uses("altered", "ROWS.at")}` },
  { title: "constant changed by array destructuring", owner: `const ROWS = [1];\n[ROWS[0]] = [2];\nexport ${uses("altered", "ROWS.at")}`, copy: `const ROWS = [1];\n[ROWS[0]] = [2];\n${uses("altered", "ROWS.at")}` },
  { title: "constant changed by object destructuring", owner: `const ROWS = [1];\n({ id: ROWS[0], ...ROWS[1] } = next);\nexport ${uses("altered", "ROWS.at")}`, copy: `const ROWS = [1];\n({ id: ROWS[0], ...ROWS[1] } = next);\n${uses("altered", "ROWS.at")}` },
  { title: "constant changed by destructuring with a default", owner: `const ROWS = [1];\n[ROWS[0] = 3] = next;\nexport ${uses("altered", "ROWS.at")}`, copy: `const ROWS = [1];\n[ROWS[0] = 3] = next;\n${uses("altered", "ROWS.at")}` },
  { title: "constant changed by a method of a cast", owner: `const ROWS = [1];\n(ROWS as number[]).push(2);\nexport ${uses("altered", "ROWS.at")}`, copy: `const ROWS = [1];\n(ROWS as number[]).push(2);\n${uses("altered", "ROWS.at")}` },
  { title: "Zod registry", owner: `import { z } from 'zod';\nconst known = z.registry();\nexport ${uses("registered", "known.add")}`, copy: `import { z } from 'zod';\nconst known = z.registry();\n${uses("registered", "known.add")}` },
  { title: "object parsed by Zod", owner: `import { z } from 'zod';\nconst state = z.looseObject({}).parse({});\nexport ${uses("parsed", "state.read")}`, copy: `import { z } from 'zod';\nconst state = z.looseObject({}).parse({});\n${uses("parsed", "state.read")}` },
  { title: "constant changed by the copy", owner: `const ROWS = [1];\nexport ${uses("halved", "ROWS.at")}`, copy: `const ROWS = [1];\nROWS.push(2);\n${uses("halved", "ROWS.at")}` },
  { title: "owner is called by the framework", owner: `export function generateMetadata${BODY}`, copy: `export function generateMetadata${BODY}`, folder: "next", ownerPath: "app/m/page.tsx", copyPath: "lib/m/metadata.ts" },
  { title: "copy is called by the framework", owner: `export function generateViewport${BODY}`, copy: `export function generateViewport${BODY}`, folder: "next", ownerPath: "lib/n/viewport.ts", copyPath: "app/n/page.tsx" },
];

const write = (path: string, source: string): void => {
  mkdirSync(join(root, path, ".."), { recursive: true });
  writeFileSync(at(path), source);
};
const place = (pair: Pair, kind: "copies" | "near", position: number) => {
  const folder = pair.folder ?? `${kind}-${String(position)}`;
  const owner = join(folder, pair.ownerPath ?? "src/owner/module.tsx");
  write(join(folder, "package.json"), pair.folder === "next" ? '{ "dependencies": { "next": "16.0.0" } }' : "{}");
  write(join(folder, "tsconfig.json"), '{ "compilerOptions": { "paths": { "@/*": ["./src/*"] } } }');
  write(join(folder, "src/shared/hash.ts"), "export const hash = String;\n");
  for (const nested of pair.packages ?? []) write(join(folder, nested, "package.json"), "{}");
  write(owner, pair.owner);
  const filename = join(folder, pair.copyPath ?? "src/copy/module.tsx");
  if (pair.onDisk === true) write(filename, pair.copy);
  return { name: pair.title, filename: at(filename), code: pair.copy, languageOptions: { parserOptions: { lang: filename.endsWith("x") ? "tsx" as const : "ts" as const } } };
};
write("loose/src/owner.ts", `export function loose${BODY}`);

for (const path of ["f", "c", "e", "a", "d", "b"]) write(`named/src/${path}.ts`, `\nexport function named${BODY}`);
write("named/src/0.ts", `function named${BODY}`);
write("named/package.json", "{}");
mkdirSync(at("named/closed"), { mode: 0o000 });

ruleTester({ cwd: root }).run("no-duplicate-module-function", rule, {
  valid: [
    ...nearMisses.map((pair, position) => place(pair, "near", position)),
    { name: "no package", filename: at("loose/src/copy.ts"), code: `function loose${BODY}` },
  ],
  invalid: [
    ...copies.map((pair, position) => ({ ...place(pair, "copies", position), errors: [{ messageId: "copiedFunction" }] })),
    {
      name: "names the first exported copy",
      filename: at("named/src/copy.ts"),
      code: `function named${BODY}`,
      errors: [{ messageId: "copiedFunction", data: { name: "named", other: "named/src/a.ts:2" } }],
    },
  ],
});
