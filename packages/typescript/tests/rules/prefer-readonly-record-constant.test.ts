import rule from "../../src/rules/prefer-readonly-record-constant.js";
import { ruleTester } from "./_tester.js";

const error = { messageId: "readonlyRecord" } as const;
const table = "const TABLE: Record<'item', number> = { item: 1 };";
const readonlyTable = "const TABLE: Readonly<Record<'item', number>> = { item: 1 };";
const defaultRead = "export function read(input: [number?]): number { let result = 0; [result = TABLE.item] = input; return result; }";
const computedKeyRead = "export function read(input: Record<number, number>): number { let result = 0; ({ [TABLE.item]: result } = input); return result; }";
const deepTable = "type Link = { next: Link }; declare const link: Link; const TABLE: Record<'item', Link> = { item: link };";
const deepMember = `TABLE.item${".next".repeat(96)}`;
const deepRead = `export function read(): Link { return ${deepMember}; }`;
const computedObjectRead = "const assign = 'keys'; export const keys = Object[assign](TABLE);";
const shadowedObjectRead = "export function read(Object: { assign: (value: unknown) => void }): void { Object.assign(TABLE); }";

ruleTester().run("prefer-readonly-record-constant", rule, {
  valid: [
    { name: "accepts a table written through a returned conditional alias", code: "const LABELS: Record<string, string> = { a: \"b\" }; export function f(c: boolean, o: Record<string, string>) { const t = c ? LABELS : o; t.x = \"1\"; return t; }" },
    { name: "accepts tables written through a conditional", code: "const USERS: Record<string, number> = {}; const ORGS: Record<string, number> = {}; export function put(org: boolean, id: string, v: number): void { const table = org ? ORGS : USERS; table[id] = v; (org ? ORGS : USERS)[id] = v; }" },
    "type Fault = 'denied' | 'missing'; const FAULT_TEXT: Readonly<Record<Fault, string>> = { denied: 'Allow access', missing: 'Connect one' }; export const text = (fault: Fault): string => FAULT_TEXT[fault];",
    "const COUNTS: Record<string, number> = {}; export function bump(key: string): void { COUNTS[key] = (COUNTS[key] ?? 0) + 1; }",
    "const SEEN: Record<string, boolean> = {}; export function forget(key: string): void { delete SEEN[key]; }",
    "const TOTALS: Record<string, number> = { a: 0 }; export function bump(): void { TOTALS.a++; }",
    "const EXTRA: Record<string, string> = {}; export function merge(next: Record<string, string>): void { Object.assign(EXTRA, next); }",
    "const TABLE: Record<string, string> = {}; export function put(key: string): void { const alias = TABLE; alias[key] = key; }",
    "const QUEUES: Record<string, number[]> = { a: [] }; export function push(value: number): void { QUEUES.a.push(value); }",
    `${table} export function update(input: [number?]): void { [TABLE.item = 2] = input; }`,
    "const TABLE: Partial<Record<'item', number>> = {}; export function update(input: { entry?: number }): void { ({ entry: TABLE.item = 2 } = input); }",
    "const TABLE: Record<'item', number[]> = { item: [] }; export function update(input: number[]): void { [...TABLE.item] = input; }",
    "const TABLE: Record<'item', { count: number }> = { item: { count: 0 } }; export function update(input: { count: number }): void { ({ ...TABLE.item } = input); }",
    `${table} export function update(): void { TABLE!.item = 2; }`,
    `${table} export function update(): void { const alias = TABLE satisfies Record<'item', number>; alias.item = 2; }`,
    `${deepTable} export function update(input: [Link?]): void { [${deepMember} = link] = input; }`,
    `${table} export function update(): void { Object['assign'](TABLE, { item: 2 }); }`,
    `${table} export { TABLE }; export function update(): void { Object['assign'](TABLE, { item: 2 }); }`,
    `${table} export default TABLE; export function update(): void { Object['assign'](TABLE, { item: 2 }); }`,
    "const TABLE: Record<'item', number[]> = { item: [] }; export function update(): void { TABLE.item.copyWithin(0, 0); }",
    "const cache: Record<string, number> = {}; declare function fill(target: Record<string, number>): void; export function warm(): void { fill(cache); }",
    "const cache: Record<string, number> = {}; declare function start(options: { cache: Record<string, number> }): void; start({ cache }); export const size = (key: string): number | undefined => cache[key];",
    "const cache: Record<string, number> = {}; export function open(): Record<string, number> { return cache; }",
    "const defaults: Record<string, number> = { a: 1 }; export function build(): typeof defaults { const out: typeof defaults = {}; out.b = defaults.a ?? 0; return out; }",
    "const counts: Record<string, number> = {}; export function bump(key: string): void { counts[key] = (counts[key] ?? 0) + 1; }",
    "const queues: Record<string, number[]> = { a: [] }; export function push(value: number): void { queues.a.push(value); }",
    "export function local(): string { const LABELS: Record<string, string> = { a: 'A' }; return LABELS.a ?? ''; }",
    "type Record<K extends string, V> = { [key in K]: V }; const LABELS: Record<'a', string> = { a: 'A' }; export const a = LABELS.a;",
    "const LABELS: Map<string, string> = new Map(); export const a = LABELS.get('a');",
    "const LABELS: Labels = { a: 'A' }; type Labels = Record<string, string>; export const a = LABELS.a;",
    { code: "const LABELS: Record<string, string> = { a: 'A' }; export const a = LABELS.a;", filename: "src/labels.test.ts" },
  ],
  invalid: [
    { name: "leaves code alone that the edit would stop from compiling: callback", code: "const LABELS: Record<string, string> = { a: \"b\" }; function update<X>(t: X, g: (t: X) => void) { g(t); } export function f() { update(LABELS, (t) => { t.x = \"1\"; }); }", output: null, errors: [{ messageId: "readonlyRecord" }] },
    { name: "leaves code alone that the edit would stop from compiling: clone", code: "const LABELS: Record<string, string> = { a: \"b\" }; export function f() { const copy = structuredClone(LABELS); copy.x = \"1\"; return copy; }", output: null, errors: [{ messageId: "readonlyRecord" }] },
    { name: "leaves code alone that the edit would stop from compiling: holder", code: "const LABELS: Record<string, string> = { a: \"b\" }; export function f() { const h = { t: LABELS }; h.t.x = \"1\"; return h; }", output: null, errors: [{ messageId: "readonlyRecord" }] },
    { name: "leaves code alone that the edit would stop from compiling: param", code: "const LABELS: Record<string, string> = { a: \"b\" }; export function f(t = LABELS) { t.x = \"1\"; return t; }", output: null, errors: [{ messageId: "readonlyRecord" }] },
    { name: "leaves code alone that the edit would stop from compiling: returned", code: "const LABELS: Record<string, string> = { a: \"b\" }; function g() { return LABELS; } export function f() { const t = g(); t.x = \"1\"; return t; }", output: null, errors: [{ messageId: "readonlyRecord" }] },
    { name: "leaves code alone that the edit would stop from compiling: values", code: "const LABELS: Record<string, string[]> = { a: [\"b\"] }; export function f() { const h = Object.assign({}, LABELS); h.x = [\"1\"]; return h; }", output: null, errors: [{ messageId: "readonlyRecord" }] },
    {
      code: "type Failure = 'PermissionDenied' | 'NotFound'; const MICROPHONE_MESSAGES: Record<Failure, string> = { PermissionDenied: 'Allow access', NotFound: 'Connect one' }; export const message = (failure: Failure): string => MICROPHONE_MESSAGES[failure];",
      output: "type Failure = 'PermissionDenied' | 'NotFound'; const MICROPHONE_MESSAGES: Readonly<Record<Failure, string>> = { PermissionDenied: 'Allow access', NotFound: 'Connect one' }; export const message = (failure: Failure): string => MICROPHONE_MESSAGES[failure];",
      errors: [error],
    },
    {
      code: "type Range = 'short' | 'long'; export const RANGE_TO_SECONDS: Record<Range, { min: number; max: number | null }> = { short: { min: 0, max: 60 }, long: { min: 60, max: null } };",
      errors: [error],
    },
    {
      code: "type Kind = 'date' | 'email' | 'url'; const KIND_TO_FORMAT: Partial<Record<Kind, 'date' | 'email'>> = { date: 'date', email: 'email' }; export const format = (kind: Kind) => KIND_TO_FORMAT[kind];",
      output: "type Kind = 'date' | 'email' | 'url'; const KIND_TO_FORMAT: Readonly<Partial<Record<Kind, 'date' | 'email'>>> = { date: 'date', email: 'email' }; export const format = (kind: Kind) => KIND_TO_FORMAT[kind];",
      errors: [error],
    },
    {
      code: "const env: Record<string, string> = { dev: 'Development' }; export { env }; export const keys = Object.keys(env);",
      errors: [error],
    },
    {
      code: "const LABELS: Record<string, string> = { a: 'A' }; export function all(): string[] { const view = LABELS; for (const key in view) void key; return Object.values(LABELS); }",
      output: "const LABELS: Readonly<Record<string, string>> = { a: 'A' }; export function all(): string[] { const view = LABELS; for (const key in view) void key; return Object.values(LABELS); }",
      errors: [error],
    },
    { code: `${table} ${defaultRead}`, output: `${readonlyTable} ${defaultRead}`, errors: [error] },
    { code: `${table} ${computedKeyRead}`, output: `${readonlyTable} ${computedKeyRead}`, errors: [error] },
    {
      code: `${deepTable} ${deepRead}`,
      output: `type Link = { next: Link }; declare const link: Link; const TABLE: Readonly<Record<'item', Link>> = { item: link }; ${deepRead}`,
      errors: [error],
    },
    { code: `${table} ${computedObjectRead}`, output: `${readonlyTable} ${computedObjectRead}`, errors: [error] },
    { code: `${table} ${shadowedObjectRead}`, output: `${readonlyTable} ${shadowedObjectRead}`, errors: [error] },
    {
      code: "const TABLE: Re\\u0063ord<'item', number> = { item: 1 }; export const value = TABLE.item;",
      output: "const TABLE: Readonly<Re\\u0063ord<'item', number>> = { item: 1 }; export const value = TABLE.item;",
      errors: [error],
    },
    { code: `type Readonly<T> = never; ${table} export const value = TABLE.item;`, errors: [error] },
    { code: `${table} export default TABLE;`, errors: [error] },
    { code: `${table} export function build(): typeof TABLE { const out: typeof TABLE = { item: 0 }; out.item = TABLE.item; return out; }`, output: null, errors: [error] },
    { code: "const table: Record<'item', number> = { item: 1 }; export default table;", errors: [error] },
    {
      code: "const labels: Record<string, string> = { a: 'A' }; export type Label = keyof typeof labels; export const label = (key: string): string | undefined => labels[key];",
      output: "const labels: Readonly<Record<string, string>> = { a: 'A' }; export type Label = keyof typeof labels; export const label = (key: string): string | undefined => labels[key];",
      errors: [error],
    },
    {
      code: `${table} export { type TABLE }; export const value = TABLE.item;`,
      output: `${readonlyTable} export { type TABLE }; export const value = TABLE.item;`,
      errors: [error],
    },
  ],
});
