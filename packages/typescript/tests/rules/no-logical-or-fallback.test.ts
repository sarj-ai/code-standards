import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { RuleTester } from "oxlint/plugins-dev";
import { afterAll, describe, it } from "vitest";

import rule from "../../src/rules/no-logical-or-fallback.js";

RuleTester.describe = describe;
RuleTester.it = it;
RuleTester.itOnly = it.only;

const TESTER = new RuleTester({
  eslintCompat: true,
  cwd: join(import.meta.dirname, "..", "fixtures"),
  languageOptions: { parserOptions: { lang: "ts" } },
});
const ERROR = { messageId: "logicalOrFallback" } as const;

function typed<Case extends object>(cases: readonly Case[]): Case[] {
  return cases.map((testCase) => ({ settings: { sarj: { typeAware: true } }, ...testCase }));
}

TESTER.run("no-logical-or-fallback", rule, {
  valid: typed([
    { name: "explicit empty-string fallback", code: 'export function title(value: string) { const trimmed = value.trim(); return trimmed === "" ? "Untitled" : trimmed; }' },
    { name: "boolean aggregation", code: 'export function allowed(isAdmin: boolean, isOwner: boolean) { return isAdmin || isOwner; }' },
    { name: "nullish fallback", code: 'declare const title: string | undefined; const result = title ?? "Untitled";' },
    { name: "nullable string remains owned upstream", code: 'declare const title: string | undefined; const result = title || "Untitled";' },
    { name: "nullable number remains owned upstream", code: 'declare const value: number | null; const result = value || 10;' },
    { name: "nullable assignment remains owned upstream", code: 'declare let value: string | undefined; value ||= "default";' },
    { name: "nullish assignment", code: 'declare let value: string | undefined; value ??= "default";' },
    { name: "boolean aggregation assignment", code: 'declare let allowed: boolean; declare const owner: boolean; allowed ||= owner;' },
    { name: "unknown assignment stays excluded", code: 'declare let value: unknown; value ||= "default";' },
    { name: "always falsy assignment stays with native owner", code: 'declare let value: 0; value ||= 0;' },
    { name: "if condition", code: 'declare const a: string, b: string; if (a || b) consume();' },
    { name: "while condition", code: 'declare const a: string, b: string; while (a || b) consume();' },
    { name: "for condition", code: 'declare const a: string, b: string; for (; a || b;) consume();' },
    { name: "ternary condition", code: 'declare const a: string, b: string; const result = a || b ? 1 : 2;' },
    { name: "logical negation", code: 'declare const a: string, b: string; const result = !(a || b);' },
    { name: "Boolean coercion", code: 'declare const a: string, b: string; const result = Boolean(a || b);' },
    { name: "Boolean callee as assertion", code: 'declare const value: string; const result = (Boolean as BooleanConstructor)(value || "default");' },
    { name: "Boolean callee satisfies", code: 'declare const value: string; const result = (Boolean satisfies BooleanConstructor)(value || "default");' },
    { name: "Boolean callee non-null assertion", code: 'declare const value: string; const result = Boolean!(value || "default");' },
    { name: "globalThis Boolean coercion", code: 'declare const value: string; const result = globalThis.Boolean(value || "default");' },
    { name: "window Boolean coercion", code: 'declare const value: string; const result = window.Boolean(value || "default");' },
    { name: "self Boolean coercion", code: 'declare const value: string; const result = self.Boolean(value || "default");' },
    { name: "quoted global Boolean coercion", code: 'declare const value: string; const result = globalThis["Boolean"](value || "default");' },
    { name: "angle assertion in a condition", code: 'declare const value: string; if (<string>(value || "default")) consume();' },
    { name: "branded booleans remain boolean aggregation", code: 'type Flag = boolean & { readonly tag: unique symbol }; declare const value: Flag, other: boolean; const result = value || other;' },
    { name: "branded truthy literal stays with native owner", code: 'type Name = "ready" & { readonly tag: unique symbol }; declare const value: Name; const result = value || "default";' },
    { name: "branded falsy literal stays with native owner", code: 'type Count = 0 & { readonly tag: unique symbol }; declare const value: Count; const result = value || 10;' },
    { name: "unresolved generic intersection remains excluded", code: 'function fallback<T>(value: T & string) { return value || "default"; }' },
    { name: "left-hand and guard", code: 'declare const a: string, b: string; const result = (a || b) && render();' },
    { name: "unknown value", code: 'declare const value: unknown; const result = value || "default";' },
    { name: "any value", code: 'declare const value: any; const result = value || "default";' },
    { name: "generic value", code: 'function fallback<T>(value: T) { return value || "default"; }' },
    { name: "object-only input stays with unnecessary-condition", code: 'declare const value: { id: string }; const result = value || { id: "default" };' },
    { name: "always truthy stays with unnecessary-condition", code: 'declare const value: "ready" | "done"; const result = value || "default";' },
    { name: "always truthy with a boolean literal stays with unnecessary-condition", code: 'declare const value: "ready" | true; const result = value || "default";' },
    { name: "always falsy with a boolean literal stays with unnecessary-condition", code: 'declare const value: "" | false; const result = value || "default";' },
    { name: "always falsy stays with unnecessary-condition", code: 'declare const value: "" | 0; const result = value || "default";' },
    { name: "comments and strings are not expressions", code: '// title || "default"\nconst source = "value || fallback";' },
    { name: "generated code is excluded", code: '// @generated\ndeclare const value: string; const result = value || "default";' },

    { name: "comparator chain", code: 'export const compareRows = (a: { count: number; name: string }, b: { count: number; name: string }) => b.count - a.count || a.name.localeCompare(b.name) || a.name.length - b.name.length;' },
    { name: "comparator helpers by name", code: 'declare function compareKeys(a: string, b: string): number; declare function cmpText(a: string, b: string): number; declare const collator: Intl.Collator; export const compareRows = (a: string, b: string) => compareKeys(a, b) || cmpText(a, b) || collator.compare(a, b) || 5;' },
    { name: "helper in an inline sort callback", code: 'declare function byRank(a: string, b: string): number; declare const rows: string[]; rows.sort((a, b) => byRank(a, b) || byRank(b, a) || 5);' },
    { name: "returned from an inline toSorted callback", code: 'declare function byRank(a: string, b: string): number; declare const rows: { toSorted(order: (a: string, b: string) => number): string[] }; rows.toSorted(function (a, b) { if (a === b) { return byRank(a, b) || 5; } return 0; });' },
    { name: "named binary compare function", code: 'declare function byRank(a: string, b: string): number; export function compareRows(a: string, b: string): number { return byRank(a, b) || byRank(b, a); } export const cmpRows = (a: string, b: string) => byRank(a, b) || 5;' },
    { name: "boolean false union with strictly truthy string literals", code: 'type Lang = "ar" | "en"; export const saved = (ready: boolean, getLang: () => Lang): Lang | null => (ready && getLang()) || null;' },
    { name: "clock hour", code: 'export const clockHour = (hour: number) => String(hour % 12 || 12);' },
    { name: "calculated divisors", code: 'export const share = (a: number, b: number) => [a - b || 1, a * b || 1, a / b || 1, a ** b || 1, a + b || 1, Math.max(a, b) || 1];' },
    { name: "calculated bigint", code: 'export const share = (a: bigint, b: bigint) => [(a - b) || 1n, a * b || 1n];' },
    { name: "same falsy value", code: 'export const same = (text: string, count: number, big: bigint) => [text || "", text || ``, count || 0, Number(text) || 0, big || 0n];' },
    { name: "divisor in place", code: 'export const share = (part: number, count: number, row: { total: number }, rows: number[]) => [part / (count || 1), part % (count || 1), part / (row.total || 1), part / (rows.reduce((a, b) => a + b, 0) || 1)];' },
    { name: "divisor in an assignment", code: 'export function share(part: number, count: number) { part /= count || 1; part %= count || 1; return part; }' },
    { name: "bigint divisor", code: 'export const share = (part: bigint, count: bigint) => part / (count || 1n);' },
    { name: "divisor in type wrappers", code: 'export const share = (part: number, count: number) => part / (((count as number) || (1 as number))! as number);' },
    { name: "lookup as a divisor", code: 'declare const totals: Record<string, number>; export const share = (part: number, key: string) => part / (totals[key] || 1);' },
    { name: "constant that only divides", code: 'export function shares(parts: number[]) { const total = parts.reduce((a, b) => a + b, 0) || 1; const first = parts[0]! / total; return parts.map((part) => first + (part % total!) * 100); }' },
    { name: "constant in type wrappers", code: 'export function share(part: number, count: number) { const total = (count || 1) as number; return part / total; }' },
    { name: "difference with any fallback", code: 'export const values = (a: number, b: number) => [a - b || 5, a % b || null, a % b || 1, a - b || Math.abs(a) * 0.1 || 1];' },
    { name: "calculated value with its falsy value", code: 'export const values = (a: number, b: number) => [Math.round(a / b) || 0, a * b || 0];' },
    { name: "same falsy value of a property", code: 'export const same = (row: { text: string; note: string }) => [row.text || "", row.note || null];' },
    { name: "same falsy value of a static quoted property", code: 'export const same = (row: { "role_id": "" | "admin"; "first_name": string }) => [row["role_id"] || null, row["first_name"] || "", row[`role_id`] || undefined];' },
    { name: "empty text to missing", code: 'export const reason = (text: string) => [text.trim() || undefined, text || null, (text as string) || (null as string | null)];' },

    { name: "untyped: non-nullable string fallback is not reported without type information", code: 'function count(value: number) { return value || 10; }', settings: { sarj: { typeAware: false } } },
  ]),
  invalid: typed([
    { name: "trimmed title fallback", code: 'export function title(value: string) { return value.trim() || "Untitled"; }', output: null, errors: [ERROR] },
    { name: "zero fallback", code: 'function count(value: number) { return value || 10; }', output: null, errors: [ERROR] },
    { name: "empty-string assignment", code: 'declare let value: string; value ||= "default";', output: null, errors: [{ messageId: "logicalOrAssignmentFallback" }] },
    { name: "number assignment", code: 'function schedule(frame: number, allocate: () => number) { frame ||= allocate(); return frame; }', output: null, errors: [{ messageId: "logicalOrAssignmentFallback" }] },
    { name: "member assignment", code: 'function schedule(state: { frame: number }, allocate: () => number) { state.frame ||= allocate(); }', output: null, errors: [{ messageId: "logicalOrAssignmentFallback" }] },
    { name: "assignment in a condition still changes the value", code: 'function check(value: string) { if (value ||= "default") consume(value); }', output: null, errors: [{ messageId: "logicalOrAssignmentFallback" }] },
    { name: "bigint zero fallback", code: 'function count(value: bigint) { return value || 10n; }', output: null, errors: [ERROR] },
    { name: "mixed primitive union", code: 'function fallback(value: string | number) { return value || "default"; }', output: null, errors: [ERROR] },
    { name: "literal union can contain an empty value", code: 'function fallback(value: "" | "ready") { return value || "default"; }', output: null, errors: [ERROR] },
    { name: "fallback under right-hand and", code: 'function title(ready: boolean, value: string) { return ready && (value || "default"); }', output: null, errors: [ERROR] },
    { name: "shadowed Boolean may consume the value", code: 'function title(Boolean: (value: string) => string, value: string) { return Boolean(value || "default"); }', output: null, errors: [ERROR] },
    { name: "wrapped shadowed Boolean may consume the value", code: 'function title(Boolean: (value: string) => string, value: string) { return (Boolean as (value: string) => string)(value || "default"); }', output: null, errors: [ERROR] },
    { name: "shadowed window may consume the value", code: 'function title(window: { Boolean(value: string): string }, value: string) { return window.Boolean(value || "default"); }', output: null, errors: [ERROR] },
    { name: "unrelated member named Boolean may consume the value", code: 'function title(api: { Boolean(value: string): string }, value: string) { return api.Boolean(value || "default"); }', output: null, errors: [ERROR] },
    { name: "branded string fallback", code: 'type Name = string & { readonly tag: unique symbol }; declare const value: Name; const result = value || "default";', output: null, errors: [ERROR] },
    { name: "branded number fallback", code: 'type Count = number & { readonly tag: unique symbol }; declare const value: Count; const result = value || 10;', output: null, errors: [ERROR] },
    { name: "branded bigint fallback", code: 'type Count = bigint & { readonly tag: unique symbol }; declare const value: Count; const result = value || 10n;', output: null, errors: [ERROR] },
    { name: "mixed branded primitive fallback", code: 'type Name = string & { readonly tag: unique symbol }; declare const value: Name | number; const result = value || "default";', output: null, errors: [ERROR] },
    { name: "number to missing", code: 'export const amount = (count: number, big: bigint) => [count || null, count || undefined, big || null];', output: null, errors: [ERROR, ERROR, ERROR] },
    { name: "text or number to missing", code: 'export const amount = (value: string | number) => value || null;', output: null, errors: [ERROR] },
    { name: "calculated value with a real fallback", code: 'export const values = (a: number, b: number) => [Math.round(a / b * 100) || 100, a * b || b, a / b || 5, a ** b || 5, a + b || 10, Math.max(a, b) || null];', output: null, errors: [ERROR, ERROR, ERROR, ERROR, ERROR, ERROR] },
    { name: "divisor chain with a real fallback", code: 'export const value = (a: number, b: number) => a - b || a * b || 5;', output: null, errors: [ERROR] },
    { name: "price lookup named like a comparison", code: 'declare function compareAtPrice(id: string): number; export const price = (id: string, list: number) => compareAtPrice(id) || list;', output: null, errors: [ERROR] },
    { name: "plain number with another fallback", code: 'function columns(count: number) { return count || 1; }', output: null, errors: [ERROR] },
    { name: "dividend", code: 'export const rate = (count: number, total: number) => (count || 1) / total;', output: null, errors: [ERROR] },
    { name: "factor inside a divisor", code: 'export const rate = (part: number, count: number, size: number) => part / (size * (count || 1));', output: null, errors: [ERROR] },
    { name: "other operators", code: 'export function rate(part: number, count: number) { part *= count || 1; return part * (count || 1); }', output: null, errors: [ERROR, ERROR] },
    { name: "divisor with a fallback that can be zero", code: 'export const rate = (part: number, count: number, other: number) => part / (count || other);', output: null, errors: [ERROR] },
    { name: "missing divisor that falls back to zero", code: 'declare const totals: Record<string, number>; export const rate = (part: number, key: string) => part / (totals[key] || 0);', output: null, errors: [ERROR] },
    { name: "invented divisor", code: 'export const rate = (bytes: number, seconds: number) => { const time = Number("x") || 30; return [bytes / (seconds || 60), bytes / time]; };', output: null, errors: [ERROR, ERROR] },
    { name: "text as a divisor", code: 'export const rate = (part: number, count: string) => part / ((count || 1) as number);', output: null, errors: [ERROR] },
    { name: "constant that divides and is shown", code: 'export function stats(sum: number, rows: number[]) { const count = rows.length || 1; return { count, mean: sum / count }; }', output: null, errors: [ERROR] },
    { name: "constant that is also a dividend", code: 'export function stats(part: number, rows: number[]) { const count = rows.length || 1; return [part / count, count / 2]; }', output: null, errors: [ERROR] },
    { name: "constant without a use", code: 'export function stats(rows: number[]) { const total = rows.length || 1; return rows; }', output: null, errors: [ERROR] },
    { name: "exported constant", code: 'declare const rows: number[]; export const total = rows.length || 1; export const share = (part: number) => part / total;', output: null, errors: [ERROR] },
    { name: "variable that can change", code: 'export function rate(part: number, rows: number[]) { let count = rows.length || 1; return part / count; }', output: null, errors: [ERROR] },
    { name: "same name in another scope", code: 'export function rate(part: number, rows: number[]) { const count = rows.length || 1; return [count, rows.map((count) => part / count)]; }', output: null, errors: [ERROR] },
    { name: "destructured default", code: 'export function rate(part: number, rows: number[]) { const { length } = rows.length || 1; return part / length; }', output: null, errors: [ERROR] },
    { name: "parsed number with another fallback", code: 'function page(text: string) { return Number(text) || 1; }', output: null, errors: [ERROR] },
    { name: "helper named like a Math function", code: 'declare const stats: { max(): number }; const result = stats.max() || 1;', output: null, errors: [ERROR] },
    { name: "unresolved name on the right", code: 'function title(value: string) { return value || DEFAULT_TITLE; }', output: null, errors: [ERROR] },
    { name: "concatenated text", code: 'function title(first: string, last: string) { return first + last || "Guest"; }', output: null, errors: [ERROR] },
    { name: "comparison that returns text", code: 'declare function compareLabels(a: string, b: string): string; const result = compareLabels("a", "b") || "same";', output: null, errors: [ERROR] },
    { name: "comparator helper with another name outside sort", code: 'declare function byRank(a: string, b: string): number; export const order = (a: string, b: string) => byRank(a, b) || a.localeCompare(b);', output: null, errors: [ERROR] },
    { name: "chain with an operand that is not calculated", code: 'export const scale = (a: number, b: number) => a - b || b || 1;', output: null, errors: [ERROR] },
    { name: "calculated right side in a chain", code: 'export const scale = (a: number, b: number) => a || a - b || 1;', output: null, errors: [ERROR, ERROR] },
    { name: "callback of another call", code: 'declare const rows: number[]; rows.map((row) => row || 1);', output: null, errors: [ERROR] },
    { name: "value inside a sort callback that is not its result", code: 'declare const rows: { rank: number }[]; rows.sort((a, b) => { const rank = a.rank || 9; return rank - b.rank; });', output: null, errors: [ERROR] },
    { name: "function declared inside a sort callback", code: 'declare const rows: { rank: number }[]; rows.sort((a, b) => { function rank(row: { rank: number }) { return row.rank || 9; } return rank(a) - rank(b); });', output: null, errors: [ERROR] },
    { name: "sort argument that is not the callback", code: 'declare const table: { sort(key: string, order: (a: number) => number): void }; table.sort("rank", (a) => a || 1);', output: null, errors: [ERROR] },
    { name: "falsy value of another type", code: 'function same(value: string | number) { return [value || "", value || 0]; }', output: null, errors: [ERROR, ERROR] },
    { name: "falsy value with a boolean on the left", code: 'function same(value: string | boolean) { return value || ""; }', output: null, errors: [ERROR] },
    { name: "boolean union with possibly-empty string literal", code: 'type MaybeLang = "" | "ar" | "en"; export const saved = (ready: boolean, getLang: () => MaybeLang) => (ready && getLang()) || null;', output: null, errors: [ERROR] },
    { name: "unary compare function is not a binary comparator", code: 'declare function rank(a: string): number; export function compareSingle(a: string): number { return rank(a) || 5; }', output: null, errors: [ERROR] },
    { name: "variadic or async compare function is not a sort comparator", code: 'export function compareVariadic(a: number, ...rest: number[]): number { return a || 5; } export async function compareAsync(a: number, b: number): Promise<number> { return a || 5; }', output: null, errors: [ERROR, ERROR] },
    { name: "zero for text", code: 'function same(value: string) { return value || 0; }', output: null, errors: [ERROR] },
    { name: "same falsy assignment", code: 'declare let value: string; value ||= "";', output: null, errors: [{ messageId: "logicalOrAssignmentFallback" }] },
    { name: "lookup", code: 'declare const labels: Record<string, string>; export const label = (key: string) => [labels[key] || "", labels[key] || null, labels[key] || undefined];', output: null, errors: [ERROR, ERROR, ERROR] },
    { name: "numeric array index lookup", code: 'declare const items: string[]; export const first = () => [items[0] || "", items[0] || null];', output: null, errors: [ERROR, ERROR] },
    { name: "static quoted property with non-empty fallback", code: 'export const role = (row: { "role_id": "" | "admin" }) => row["role_id"] || "viewer";', output: null, errors: [ERROR] },
    { name: "lookup at the end of a chain", code: 'declare const labels: Record<string, string>; export const label = (text: string) => text || labels[text] || null;', output: null, errors: [ERROR, ERROR] },
    { name: "lookup at the start of a chain", code: 'declare const labels: Record<string, string>; export const label = (text: string) => labels[text] || text || null;', output: null, errors: [ERROR] },
    { name: "shadowed undefined", code: 'function title(value: string, undefined: string) { return value || undefined; }', output: null, errors: [ERROR] },
    { name: "nonboolean call argument in a condition", code: 'function check(value: string) { if (consume(value || "default")) work(); }', output: null, errors: [ERROR] },
  ]),
});

const solution = mkdtempSync(join(tmpdir(), "logical-or-solution-"));
afterAll(() => rmSync(solution, { recursive: true, force: true }));
writeFileSync(join(solution, "tsconfig.json"), JSON.stringify({
  files: [],
  references: [{ path: "./tsconfig.loose.json" }, { path: "./tsconfig.strict.json" }],
}));
const FALLBACK = 'export function label(header: string) { return header.replace(/^===\\s*/, "") || "Text"; }';
for (const [name, strictNullChecks] of [["loose", false], ["strict", true]] as const) {
  writeFileSync(join(solution, `tsconfig.${name}.json`), JSON.stringify({
    compilerOptions: { composite: true, strictNullChecks, types: [] },
    files: [`${name}.ts`],
  }));
  writeFileSync(join(solution, `${name}.ts`), FALLBACK);
}

TESTER.run("no-logical-or-fallback in referenced projects", rule, {
  valid: typed([
    { name: "loose referenced project", filename: join(solution, "loose.ts"), code: FALLBACK },
    { name: "file outside referenced projects", filename: join(solution, "outside.ts"), code: FALLBACK },
    {
      name: "nullable value in strict referenced project",
      filename: join(solution, "strict.ts"),
      code: 'declare const title: string | undefined; const result = title || "Untitled";',
    },
  ]),
  invalid: typed([
    { name: "strict referenced project", filename: join(solution, "strict.ts"), code: FALLBACK, errors: [ERROR] },
  ]),
});
