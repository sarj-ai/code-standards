import rule from "../../src/rules/prefer-readonly-array-parameter.js";
import { ruleTester } from "./_tester.js";

const error = { messageId: "readonlyArrayParameter" } as const;

ruleTester().run("prefer-readonly-array-parameter", rule, {
  valid: [
    "export function total(rows: readonly number[]): number { return rows.reduce((sum, row) => sum + row, 0); }",
    "export function append(rows: number[], row: number): void { rows.push(row); }",
    "export function order(rows: number[]): void { rows.sort((a, b) => a - b); }",
    "export function reset(rows: number[]): void { rows.length = 0; }",
    "export function swap(rows: number[]): void { rows[0] = rows[1] ?? 0; }",
    "export function bump(rows: number[]): void { rows[0]++; }",
    "export function swapAll(rows: number[]): void { [rows[0], rows[1]] = [1, 2]; }",
    "export function same(rows: number[]): number[] { return rows; }",
    "export function store(rows: number[]): void { cache.set('rows', rows); } const cache = new Map<string, number[]>();",
    "export function alias(rows: number[]): void { const copy = rows; copy.push(1); }",
    "export function wrap(rows: number[]): { rows: number[] } { return { rows }; }",
    "export function method(rows: number[]): void { const push = rows.push; push.call(rows, 1); }",
    "export function rest(...rows: number[]): number { return rows.length; }",
    "export function list(rows: Array<number>): number { return rows.length; }",
    "export function shape(rows: number[]): void { type Rows = typeof rows; const empty: Rows = []; empty.push(1); }",
    "export function shadow(rows: number[]): Set<number> { const Set = (values: number[]) => values; return new Set(rows); }",
    "export function grow(rows: number[]): number { return add(rows); } function add(values: number[]): number { values.push(1); return values.length; }",
    "export function first(rows: number[]): number { return pick(...[0], rows); } function pick(index: number, values: readonly number[]): number { return values[index] ?? 0; }",
    "export function loop(rows: number[]): number { return rows.length > 1 ? loop(rows.slice(1)) : count(rows); } function count(values: number[]): number { values.pop(); return 0; }",
    "export function twice(rows: number[]): number { return take(rows, 0) + take(rows, 1); } function take(values: number[], index: number): number { values.sort(); return values[index] ?? 0; }",
    "export type Handler = (rows: number[]) => void;",
    "export declare function external(rows: number[]): number;",
    "export function pick(rows: number[], other: number[]): number[] { return rows.length > 0 ? rows : other; }",
    "export function orEmpty(rows: number[] | null): number[] { return rows ?? []; }",
    "export function orderAny(rows: number[] | null): number[] { return (rows ?? []).sort(); }",
    "export function setFirst(rows: number[], other: number[], use: boolean): void { (use ? rows : other)[0] = 1; other.pop(); }",
    "export function guarded(rows: number[], on: boolean): number[] | false { return on && rows; }",
    "export function custom(rows: number[]): void { writer.parse(rows); } declare const writer: { parse(rows: number[]): void };",
    "export function context(rows: number[]): void { RowSchema.parse(1, rows); } declare const RowSchema: { parse(row: number, rows: number[]): void };",
    "export function refine(rows: number[]): void { RowSchema.register(rows); } declare const RowSchema: { register(rows: number[]): void };",
    "export function localSpawn(args: string[]): void { spawnSync('node', args); } declare function spawnSync(command: string, args: string[]): void;",
    "import { spawnSync } from './process.js'; export function wrapped(args: string[]): void { spawnSync('node', args); }",
    "import { exec } from 'node:child_process'; export function shell(args: string[]): void { exec('node', args); }",
    { code: "export function size(rows: number[]): number { return rows.length; }", filename: "src/size.test.ts" },
  ],
  invalid: [
    {
      code: "export function stage(rows: string[]): string | null { return match(rows, 'a') ?? match(rows, 'b'); } function match(values: string[], name: string): string | null { return values.find(value => value === name) ?? null; }",
      output: "export function stage(rows: readonly string[]): string | null { return match(rows, 'a') ?? match(rows, 'b'); } function match(values: readonly string[], name: string): string | null { return values.find(value => value === name) ?? null; }",
      errors: [error, error],
    },
    {
      code: "export function sum(rows: number[], index = 0): number { return index < rows.length ? (rows[index] ?? 0) + sum(rows, index + 1) : 0; }",
      output: "export function sum(rows: readonly number[], index = 0): number { return index < rows.length ? (rows[index] ?? 0) + sum(rows, index + 1) : 0; }",
      errors: [error],
    },
    {
      code: "export function summary(rows: number[]): number { return total(rows) / count(rows); } function total(values: readonly number[]): number { return values.reduce((a, b) => a + b, 0); } const count = (values: number[]): number => values.length;",
      output: "export function summary(rows: readonly number[]): number { return total(rows) / count(rows); } function total(values: readonly number[]): number { return values.reduce((a, b) => a + b, 0); } const count = (values: readonly number[]): number => values.length;",
      errors: [error, error],
    },
    {
      code: "export function hasUnpriced(lines: Line[]): boolean { return lines.some(line => line.price === null); } type Line = { price: number | null };",
      output: "export function hasUnpriced(lines: readonly Line[]): boolean { return lines.some(line => line.price === null); } type Line = { price: number | null };",
      errors: [error],
    },
    {
      code: "export function lastAt(attempts: Attempt[]): string | null { for (const attempt of attempts) if (attempt.at) return attempt.at; return attempts[attempts.length - 1]?.at ?? null; } type Attempt = { at: string | null };",
      output: "export function lastAt(attempts: readonly Attempt[]): string | null { for (const attempt of attempts) if (attempt.at) return attempt.at; return attempts[attempts.length - 1]?.at ?? null; } type Attempt = { at: string | null };",
      errors: [error],
    },
    {
      code: "export const ids = (rows: { id: string }[] | undefined): Set<string> => new Set(rows?.map(row => row.id));",
      output: "export const ids = (rows: readonly { id: string }[] | undefined): Set<string> => new Set(rows?.map(row => row.id));",
      errors: [error],
    },
    {
      code: "export function widest(rows: number[], fallback = 0): number { if (!rows.length) return fallback; const [first] = rows; return Math.max(first ?? fallback, ...rows); }",
      output: "export function widest(rows: readonly number[], fallback = 0): number { if (!rows.length) return fallback; const [first] = rows; return Math.max(first ?? fallback, ...rows); }",
      errors: [error],
    },
    {
      code: "export function unique(rows: string[] = []): string[] { return Array.from(new Set(rows)).toSorted(); }",
      output: "export function unique(rows: readonly string[] = []): string[] { return Array.from(new Set(rows)).toSorted(); }",
      errors: [error],
    },
    {
      code: "export function edit(rows: { name: string }[]): void { for (const row of rows) row.name = row.name.trim(); rows[0]!.name = ''; }",
      output: "export function edit(rows: readonly { name: string }[]): void { for (const row of rows) row.name = row.name.trim(); rows[0]!.name = ''; }",
      errors: [error],
    },
    {
      code: "export function reason(loc: string[] | undefined): string { return (loc ?? []).filter(Boolean).join('.'); }",
      output: "export function reason(loc: readonly string[] | undefined): string { return (loc ?? []).filter(Boolean).join('.'); }",
      errors: [error],
    },
    {
      code: "export function longest(rows: number[], other: number[]): number { return Math.max(...(rows.length > 0 ? rows : other)); }",
      output: "export function longest(rows: readonly number[], other: readonly number[]): number { return Math.max(...(rows.length > 0 ? rows : other)); }",
      errors: [error, error],
    },
    {
      code: "export function some(rows: number[] | null): boolean { return rows && rows.length > 0 ? true : false; }",
      output: "export function some(rows: readonly number[] | null): boolean { return rows && rows.length > 0 ? true : false; }",
      errors: [error],
    },
    {
      code: "export function parse(ids: string[]): unknown { return IdsSchema.parse(ids); } declare const IdsSchema: { parse(input: unknown): unknown };",
      output: "export function parse(ids: readonly string[]): unknown { return IdsSchema.parse(ids); } declare const IdsSchema: { parse(input: unknown): unknown };",
      errors: [error],
    },
    {
      code: "export function check(ids: string[] | null): unknown { return ZIds.safeParse(ids ?? []); } declare const ZIds: { safeParse(input: unknown): unknown };",
      output: "export function check(ids: readonly string[] | null): unknown { return ZIds.safeParse(ids ?? []); } declare const ZIds: { safeParse(input: unknown): unknown };",
      errors: [error],
    },
    {
      code: "import { spawnSync as run } from 'node:child_process'; export function codegen(command: string, args: string[]): number { return run(command, args, { stdio: 'inherit' }).status ?? 1; }",
      output: "import { spawnSync as run } from 'node:child_process'; export function codegen(command: string, args: readonly string[]): number { return run(command, args, { stdio: 'inherit' }).status ?? 1; }",
      errors: [error],
    },
  ],
});
