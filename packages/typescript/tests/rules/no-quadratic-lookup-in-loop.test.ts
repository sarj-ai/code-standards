import { join } from "node:path";

import { RuleTester } from "oxlint/plugins-dev";
import { describe, it } from "vitest";

import rule from "../../src/rules/no-quadratic-lookup-in-loop.js";

RuleTester.describe = describe;
RuleTester.it = it;
RuleTester.itOnly = it.only;

const INCLUDES_EXAMPLE =
  "export function filterAllowed(items: readonly string[], allowed: readonly string[]): string[] { return items.filter((item) => allowed.includes(item)); }";

const INCLUDES_FIXED =
  "export function filterAllowed(items: readonly string[], allowed: readonly string[]): string[] { const allowedSet = new Set(allowed); return items.filter((item) => allowedSet.has(item)); }";

const UNTYPED_TESTER = new RuleTester({
  eslintCompat: true,
  languageOptions: { parserOptions: { lang: "ts" } },
});

UNTYPED_TESTER.run("no-quadratic-lookup-in-loop without types", rule, {
  valid: [
    { code: INCLUDES_EXAMPLE, settings: { sarj: { typeAware: false } } },
  ],
  invalid: [],
});

const TYPED_TESTER = new RuleTester({
  eslintCompat: true,
  cwd: join(import.meta.dirname, "..", "fixtures"),
  languageOptions: { parserOptions: { lang: "ts" } },
});

const TYPE_AWARE = { sarj: { typeAware: true } };
function typed(cases: RuleTester.TestCases): RuleTester.TestCases {
  return {
    valid: cases.valid.map((test) => ({ ...(typeof test === "string" ? { code: test } : test), settings: TYPE_AWARE })),
    invalid: cases.invalid.map((test) => ({ ...test, settings: TYPE_AWARE })),
  };
}

TYPED_TESTER.run("no-quadratic-lookup-in-loop", rule, typed({
  valid: [
    {
      name: "Set membership lookup in filter",
      code: "export function filterAllowed(items: readonly string[], allowed: readonly string[]): string[] { const set = new Set(allowed); return items.filter((item) => set.has(item)); }",
    },
    {
      name: "string.includes inside loop is NOT an array",
      code: "export function countMatches(lines: string[], needle: string): number { let n = 0; for (const line of lines) { if (line.includes(needle)) n += 1; } return n; }",
    },
    {
      name: "string.indexOf and lastIndexOf inside loop are NOT arrays",
      code: "export function findPositions(text: string, tokens: string[]): number[] { return tokens.map((token) => text.indexOf(token) + text.lastIndexOf(token)); }",
    },
    {
      name: "outer string.includes inside loop is NOT an array",
      code: "export function hasAll(html: string, routes: string[]): boolean { for (const route of routes) { if (!html.includes(route)) return false; } return true; }",
    },
    {
      name: "receiver bound inside loop iteration",
      code: "export function findAdmins(users: { roles: string[] }[]): boolean { for (const user of users) { if (user.roles.includes('admin')) return true; } return false; }",
    },
    {
      name: "tiny constant array literal receiver",
      code: "const ALLOWED = ['a', 'b', 'c'] as const; export function check(items: string[]): string[] { return items.filter((item) => ALLOWED.includes(item)); }",
    },
    {
      name: "small fixed-length tuple receiver type",
      code: "export function check(items: string[], allowed: readonly ['a', 'b', 'c']): string[] { return items.filter((item) => allowed.includes(item)); }",
    },
    {
      name: "small fixed-length tuple outer iterable",
      code: "export function pickLocales(locales: readonly ['en', 'ar', 'ur'], available: readonly string[]): string[] { return locales.filter((locale) => available.includes(locale)); }",
    },
    {
      name: "two-element nullable tuple outer iterable",
      code: "export function matchPair(pair: [string | null, string | null], rows: { index: number }[]): ({ index: number } | undefined)[] { return pair.map((_, idx) => rows.find((row) => row.index === idx)); }",
    },
    {
      name: "non-expanding transform over small fixed-length tuple outer iterable",
      code: "export function pickActive(locales: readonly ['en', 'ar', 'ur'], available: readonly string[]): boolean[] { return locales.filter((l) => l !== 'ur').map((l) => available.includes(l)); }",
    },
    {
      name: "small static Set and Map outer iterables",
      code: "export function checkStaticCollections(allowed: string[]): boolean { for (const key of new Set(['a', 'b'])) { if (allowed.includes(key)) return true; } for (const [key] of new Map([['a', 1], ['b', 2]])) { if (allowed.includes(key)) return true; } return false; }",
    },
    {
      name: "small static Object.entries and Object.keys outer iterables",
      code: "const CONFIG = Object.freeze({ a: 1, b: 2 }); export function checkStaticObject(allowed: string[]): boolean { for (const [key] of Object.entries(CONFIG)) { if (allowed.includes(key)) return true; } for (const key of Object.keys({ x: 1, y: 2 })) { if (allowed.includes(key)) return true; } return false; }",
    },
    {
      name: "small static Array.from and Map.groupBy iterables are bounded",
      code: "const SMALL = ['a', 'b'] as const; export function checkSmallStatic(allowed: string[]) { const mapped = Array.from(SMALL, (k) => allowed.includes(k)); const fromSet = Array.from(new Set(['a', 'b'])); const grouped = Map.groupBy(fromSet, (k) => allowed.includes(k)); return { mapped, grouped }; }",
    },
    {
      name: "spread of tiny constant arrays",
      code: "const A = ['a', 'b'] as const; const B = ['c', 'd'] as const; const ALL: readonly string[] = [...A, ...B]; export function check(items: string[]): string[] { return items.filter((item) => ALL.includes(item)); }",
    },
    {
      name: "reassigned cursor inside while loop",
      code: "interface Scope { variables: { name: string }[]; upper: Scope | null } export function walk(scope: Scope | null, target: string): boolean { let current = scope; while (current !== null) { if (current.variables.find((v) => v.name === target)) return true; current = current.upper; } return false; }",
    },
    {
      name: "tiny constant outer iterable",
      code: "export function check(allowed: string[]): boolean { for (const key of ['a', 'b']) { if (allowed.includes(key)) return true; } return false; }",
    },
    {
      name: "unconditional return right after lookup in statement loop",
      code: "export function firstMatch(blocks: { title: string; ok: boolean }[], records: { title: string }[]): { title: string } | null { for (const block of blocks) { if (!block.ok) continue; const hit = records.find((r) => r.title === block.title); return hit ?? null; } return null; }",
    },
    {
      name: "multi-branch unconditional return after lookup in statement loop",
      code: "export function nearest(list: string[], seen: Set<string>, other: string[]): string | null { for (let i = list.length - 1; i >= 0; i -= 1) { const item = list[i]; if (item === undefined || !seen.has(item)) continue; const pos = other.indexOf(item); if (pos > 4) return null; return item; } return null; }",
    },
    {
      name: "unconditional break or throw after lookup in statement loop",
      code: "export function findFirstOrThrow(items: string[], records: { id: string }[]): { id: string } | undefined { let found: { id: string } | undefined; for (const item of items) { if (item === '') continue; found = records.find((r) => r.id === item); if (found === undefined) throw new Error('missing'); break; } return found; }",
    },
    {
      name: "try-catch where both try and catch exit unconditionally",
      code: "export function findSafe(items: string[], records: { id: string }[]): { id: string } | null { for (const item of items) { try { const hit = records.find((r) => r.id === item); return hit ?? null; } catch { return null; } } return null; }",
    },
    {
      name: "switch case that returns unconditionally exits the loop",
      code: "export function dispatchFirst(items: { kind: string; id: string }[], records: { id: string }[]): { id: string } | undefined { for (const item of items) { switch (item.kind) { case 'a': { const hit = records.find((r) => r.id === item.id); return hit; } default: continue; } } return undefined; }",
    },
    {
      name: "non-array union receiver excluded",
      code: "export function checkUnion(items: string[], allowed: string | string[]): boolean[] { return items.map((item) => allowed.includes(item)); }",
    },
    {
      name: "predicate find without key equality",
      code: "export function dispatch(events: string[], handlers: { matches(e: string): boolean }[]): void { for (const event of events) { handlers.find((handler) => handler.matches(event)); } }",
    },
    {
      name: "predicate with dynamic computed key excluded",
      code: "export function lookup(items: string[], records: Record<string, string>[], field: string): (Record<string, string> | undefined)[] { return items.map((item) => records.find((row) => row[field] === item)); }",
    },
    {
      name: "predicate key fallbacks that are not a nullish static string excluded",
      code: "export function buckets(keys: readonly string[], rows: readonly { id?: string; alt?: string }[]): unknown[] { return keys.map((key) => [rows.filter((row) => (row.id ?? key) === key), rows.filter((row) => (row.id || '?') === key), rows.filter((row) => (row.id ?? row.alt) === key)]); }",
    },
    {
      name: "key equality beside a range or computed condition excluded",
      code: "declare function isOpen(row: unknown): boolean; export function windows(points: { at: number }[], rows: { kind: string; from: number; to: number }[], kind: string): unknown[] { return points.map((point) => [rows.filter((row) => row.from <= point.at && row.to > point.at), rows.find((row) => row.from === point.at && row.to > point.at), rows.some((row) => row.kind === kind && row.to > point.at), rows.find((row) => row.from === point.at && isOpen(row))]); }",
    },
    {
      name: "key that never changes on an array that the loop changes excluded",
      code: "export function assign(jobs: string[], workers: { state: string; job: string }[]): void { for (const job of jobs) { const free = workers.find((worker) => worker.state === 'idle'); if (free) free.job = job; else workers.push({ state: 'busy', job }); } }",
    },
    {
      name: "literal arrays that only a few statements or a short loop extend excluded",
      code: "export function flags(items: string[], verbose: boolean): string[] { const known = ['a', 'b']; if (verbose) known.push('c', ...['d', 'e']); for (const extra of ['f', 'g']) known.push(extra); known.splice(0, 1); return items.filter((item) => known.includes(item)); }",
    },
    {
      name: "array created for each outer item excluded as the outer iterable and receiver",
      code: "export function pairs(rows: string[][]): number { let count = 0; for (const row of rows) { const ends = ['a']; if (row.length > 1) ends.push('b'); for (const end of ends) if (row.includes(end)) count += 1; } return count; }",
    },
    {
      name: "counters in a fixed literal excluded",
      code: "export function peaks(rows: { k: number }[], names: { k: number }[]): unknown[] { const totals = [0, 0, 0]; const counts: Record<string, number> = { low: 0, high: 0 }; for (const row of rows) { totals[row.k]! += 1; counts['low']! += 1; } return [totals.map((_, k) => names.find((x) => x.k === k)), Object.keys(counts).map((k) => names.find((x) => String(x.k) === k))]; }",
    },
    {
      name: "conditional spread of short literals excluded",
      code: "export function flags(items: string[], verbose: boolean): string[] { const known = ['a']; known.push(...(verbose ? ['b', 'c'] : [])); for (const extra of verbose ? ['d'] : ['e']) known.push(extra); return items.filter((item) => known.includes(item)); }",
    },
    {
      name: "loop with a small literal bound excluded",
      code: "export function draw(next: () => string, allowed: string[]): string[] { const picked: string[] = []; while (picked.length < 3) { const item = next(); if (!picked.includes(item)) picked.push(item); } for (let i = 0; i < 3; i += 1) { if (!allowed.includes(next())) picked.push(next()); } return picked; }",
    },
    {
      name: "loop with a small named const bound excluded",
      code: "const TICKS = 4; export function buildTicks(labels: string[]): { label: string }[] { const ticks: { label: string }[] = []; for (let i = 0; i < TICKS; i += 1) { const label = labels[i] ?? ''; if (!ticks.some((tick) => tick.label === label)) ticks.push({ label }); } return ticks; }",
    },
    {
      name: "Array.from with small length object and small slice bounds excluded",
      code: "const WORK_DAYS = 5; export function scan(meetings: { date: string }[], raw: { tag: string }[], allowed: string[]): { date: string }[] { const dates = Array.from({ length: WORK_DAYS }, (_, i) => String(i)); Array.from({ length: WORK_DAYS }, (_, i) => allowed.includes(String(i))); const pains: { tag: string }[] = []; for (const entry of raw.slice(0, 6)) { if (!pains.some((pain) => pain.tag === entry.tag)) pains.push(entry); } return meetings.filter((m) => dates.includes(m.date)); }",
    },
    {
      name: "conditional small slice, loop, and Array.from bounds excluded",
      code: "export function preview(raw: string[], allowed: string[], expanded: boolean, compact: boolean) { const limit = expanded ? 8 : 3; const a = raw.slice(0, expanded ? 4 : 3).map((x) => allowed.includes(x)); const b = raw.slice(compact ? 2 : 4, expanded ? 8 : 6).map((x) => allowed.includes(x)); const c = raw.slice(0, limit).map((x) => allowed.includes(x)); const d = Array.from({ length: expanded ? 4 : 3 }, (_, i) => allowed.includes(String(i))); let hits = 0; for (let i = 0; i < (expanded ? 4 : 3); i += 1) { if (allowed.includes(raw[i] ?? '')) hits += 1; } return { a, b, c, d, hits }; }",
    },
    {
      name: "array that loses or moves elements in the loop excluded",
      code: "export function prune(items: string[], list: string[]): number { const recent: string[] = []; let repeats = 0; for (const item of items) { const at = list.indexOf(item); if (at !== -1) list.splice(at, 1); if (recent.includes(item)) repeats += 1; recent.push(item); if (recent.length > 50) recent.shift(); } return repeats; }",
    },
    {
      name: "push right before the loop ends adds one element",
      code: "export function first(items: string[], rows: string[]): string[] { const known = ['a']; for (const row of rows) { if (row === '') continue; known.push(row); break; } return items.filter((item) => known.includes(item)); }",
    },
    {
      name: "reduce accumulator that the callback replaces or only reads excluded",
      code: "export function narrow(filters: string[], rows: { tag: string }[]): unknown { return [filters.reduce((left, tag) => left.filter((row) => row.tag === tag), rows), filters.reduce((all, tag) => (all.includes(tag) ? all : [...all, tag]), [] as string[])]; }",
    },
    {
      name: "composite key that never changes excluded because the loop may change the elements",
      code: "interface Task { status: string; lang: string } export function start(workers: string[], tasks: Task[], pending: string, lang: string): void { for (const worker of workers) { const task = tasks.find((row) => row.status === pending && row.lang === lang); if (task) task.status = worker; } }",
    },
    {
      name: "key equality beside a literal discriminant excluded",
      code: "type Part = { kind: 'text'; id: string; text: string } | { kind: 'image'; id: string }; export function texts(ids: string[], parts: Part[]): unknown[] { return ids.map((id) => parts.find((part) => part.kind === 'text' && part.id === id)); }",
    },
    {
      name: "alternative conditions excluded",
      code: "export function either(ids: string[], rows: { id: string; alias: string }[]): unknown[] { return ids.map((id) => [rows.find((row) => row.id === id || row.alias === id), rows.find((row) => (row.id === id || row.alias === id) && row.id !== '')]); }",
    },
    {
      name: "composite key over a small tuple or after a loop exit excluded",
      code: "export function cells(ids: readonly ['a', 'b'], rows: { id: string; pad: number }[], pad: number): unknown { const few = ids.map((id) => rows.filter((row) => row.id === id && row.pad === pad)); for (const id of rows.map((row) => row.id)) { return [few, rows.find((row) => row.id === id && row.pad === pad)]; } return few; }",
    },
    {
      name: "predicate with defaulted destructured parameter excluded",
      code: "export function lookup(items: string[], records: { id?: string }[]): ({ id?: string } | undefined)[] { return items.map((item) => records.find(({ id = 'none' }) => id === item)); }",
    },
    {
      name: "sort and toSorted over small static array or small static lookup receiver excluded",
      code: "const SMALL = ['a', 'b', 'c'] as const; export function order(items: string[], dynamic: string[]) { return [SMALL.toSorted((a, b) => dynamic.indexOf(a) - dynamic.indexOf(b)), items.sort((a, b) => SMALL.indexOf(a) - SMALL.indexOf(b))]; }",
    },
    {
      name: "forward-referenced module-level const small array inside function body (stepdown order) excluded",
      code: "export function channelOptions(attempts: { channel: string }[]) { return CHANNEL_ORDER.map((channel) => attempts.find((item) => item.channel === channel)); } const CHANNEL_ORDER = ['call', 'push', 'chat'] as const;",
    },
    {
      name: "forward-referenced exported module-level const small array receiver inside function body excluded",
      code: "export function keep(items: string[]) { return items.filter((item) => ALLOWED.includes(item)); } export const ALLOWED: readonly string[] = ['a', 'b', 'c'];",
    },
    {
      name: "forward-referenced module-level const non-literal string[] array as outer iterable inside deferred arrow function excluded",
      code: "export const channelOptions = (attempts: { channel: string }[]) => ORDER.map((channel) => attempts.find((item) => item.channel === channel)); const ORDER: readonly string[] = ['call', 'push', 'chat'];",
    },
    {
      name: "same-file z.enum().options small list excluded as outer iterable and receiver",
      code: "import { z } from 'zod'; const KEYS = ['a', 'b', 'c'] as const; const KeySchema = z.enum(KEYS); const InlineSchema = z.enum(['x', 'y']); export function match(rows: { key: string }[]) { return [KeySchema.options.map((k) => rows.find((r) => r.key === k)), rows.filter((r) => InlineSchema.options.includes(r.key))]; }",
    },
    {
      name: "changing-array loops capped by direct early-exit length guard excluded",
      code: [
        "const MIN_CHIPS = 2;",
        "const MAX_CITED = 8;",
        "export function bounded(fallback: string[], kept: string[], raw: unknown[]) {",
        "  for (const chip of fallback) {",
        "    if (kept.length >= MIN_CHIPS) break;",
        "    if (!kept.includes(chip)) kept.push(chip);",
        "  }",
        "  const calls: string[] = [];",
        "  for (const c of raw) {",
        "    if (typeof c !== 'string') continue;",
        "    if (!calls.includes(c)) calls.push(c);",
        "    if (calls.length >= MAX_CITED) break;",
        "  }",
        "  const strict: string[] = [];",
        "  for (const c of fallback) {",
        "    if (strict.length > 7) break;",
        "    if (!strict.includes(c)) strict.push(c);",
        "  }",
        "  const flipped: string[] = [];",
        "  for (let i = 0; i < fallback.length; i += 1) {",
        "    if (8 <= flipped.length) { break; }",
        "    if (!flipped.includes(fallback[i] ?? '')) flipped.push(fallback[i] ?? '');",
        "  }",
        "  const ret: string[] = [];",
        "  let idx = 0;",
        "  while (idx < fallback.length) {",
        "    if (7 < ret.length) return ret;",
        "    const item = fallback[idx] ?? '';",
        "    idx += 1;",
        "    if (!ret.includes(item)) ret.push(item);",
        "  }",
        "  return { kept, calls, strict, flipped, ret };",
        "}",
      ].join("\n"),
    },
    {
      name: "test file excluded",
      filename: "tests/filter.test.ts",
      code: INCLUDES_EXAMPLE,
    },
    {
      name: "generated file excluded",
      filename: "src/filter.generated.ts",
      code: INCLUDES_EXAMPLE,
    },
  ],
  invalid: [
    {
      name: "autofix hoists one Set per pass and keeps the statement's indentation",
      code: [
        "export function split(names: string[], on: string[], off: string[]) {",
        "  if (names.length === 0) return [];",
        "  return names.filter((name) => on.includes(name) || off.includes(name)).map((name) => name.trim());",
        "}",
      ].join("\n"),
      output: [
        "export function split(names: string[], on: string[], off: string[]) {",
        "  if (names.length === 0) return [];",
        "  const onSet = new Set(on);",
        "  return names.filter((name) => onSet.has(name) || off.includes(name)).map((name) => name.trim());",
        "}",
      ].join("\n"),
      errors: [{ messageId: "quadraticIncludes" }, { messageId: "quadraticIncludes" }],
    },
    {
      name: "autofix hoists before an unbraced if",
      code: "export function pick(items: string[], ids: string[], all: boolean): string[] { if (!all) return items.filter((item) => ids.includes(item)); return items; }",
      output: "export function pick(items: string[], ids: string[], all: boolean): string[] { const idsSet = new Set(ids); if (!all) return items.filter((item) => idsSet.has(item)); return items; }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "autofix declares a second Set for the same array only once",
      code: "export function twice(items: string[], ids: string[]) { const kept = items.filter((item) => ids.includes(item)); const dropped = items.filter((item) => !ids.includes(item)); return { kept, dropped }; }",
      output: "export function twice(items: string[], ids: string[]) { const idsSet = new Set(ids); const kept = items.filter((item) => idsSet.has(item)); const dropped = items.filter((item) => !ids.includes(item)); return { kept, dropped }; }",
      errors: [{ messageId: "quadraticIncludes" }, { messageId: "quadraticIncludes" }],
    },
    ...[
      ["callback that calls an unknown function", "export function keep(items: string[], ids: string[], log: (item: string) => void): string[] { return items.filter((item) => { log(item); return ids.includes(item); }); }"],
      ["callback passed by name earlier in the chain", "export function keep(items: string[], ids: string[], visit: (item: string) => string): string[] { return items.map(visit).filter((item) => ids.includes(item)); }"],
      ["call evaluated earlier in the statement", "export function keep(items: string[], ids: string[], load: () => number): unknown[] { return [load(), items.filter((item) => ids.includes(item))]; }"],
      ["lazy iterator that runs the callback later", "export function fresh(source: Map<string, string>, seen: string[]): string[] { const values = source.values(); const unseen = values.filter((value) => !seen.includes(value)); const out: string[] = []; for (const value of unseen) { seen.push(value); out.push(value); } return out; }"],
      ["statement inside a loop", "export function count(rows: { tags: string[] }[], ids: string[]): number { let n = 0; for (const row of rows) { if (row.tags.some((tag) => ids.includes(tag))) n += 1; } return n; }"],
      ["statement inside an outer callback", "export function keep(rows: { tags: string[] }[], ids: string[]) { return rows.filter((row) => { return row.tags.some((tag) => ids.includes(tag)); }); }"],
      ["parameter default that calls a function", "export function keep(items: { id?: string }[], ids: string[], next: () => string) { return items.filter(({ id = next() }) => ids.includes(id)); }"],
      ["array declared in the same statement", "export function keep(items: string[], load: string[]) { const ids = load, kept = items.filter((item) => ids.includes(item)); return kept; }"],
      ["async callback", "export function keep(items: string[], ids: string[]) { return items.map(async (item) => ids.includes(item)); }"],
      ["class field", "export function make(items: string[], ids: string[]) { return class { kept = items.filter((item) => ids.includes(item)); }; }"],
      ["comment inside the lookup", "export function keep(items: string[], ids: string[]): string[] { return items.filter((item) => ids /* known */.includes(item)); }"],
      ["loop condition evaluated again", "export function drain(items: string[], ids: string[]): void { while (items.some((item) => ids.includes(item))) items.pop(); }"],
      ["narrowed nullable array", "export function keep(items: string[], ids: string[] | null): string[] { return ids === null ? items : items.filter((item) => ids.includes(item)); }"],
      ["reassigned array", "export function keep(items: string[], ids: string[]): string[] { ids = ids.slice(1); return items.filter((item) => ids.includes(item)); }"],
      ["expression-bodied function", "export const keep = (items: string[], ids: string[]): string[] => items.filter((item) => ids.includes(item));"],
      ["start index", "export function keep(items: string[], ids: string[]): string[] { return items.filter((item) => ids.includes(item, 1)); }"],
      ["Set name already used", "export function keep(items: string[], ids: string[], idsSet: string): string[] { return items.filter((item) => ids.includes(item) || item === idsSet); }"],
      ["shadowed Set", "class Set { constructor(readonly ids: string[]) {} } export function keep(items: string[], ids: string[]) { return [items.filter((item) => ids.includes(item)), Set]; }"],
      ["comment attached to the statement", "export function keep(items: string[], ids: string[]): string[] {\n  // Only the known ones.\n  return items.filter((item) => ids.includes(item));\n}"],
    ].map(([name, code]) => ({
      name: `no autofix: ${name}`,
      code: code ?? "",
      output: null,
      errors: [{ messageId: "quadraticIncludes" }],
    })),
    ...([
      ["callback dedupe", "seen", "includes", "export function dedupe(items: string[], seen: string[]): string[] { return items.filter((item) => !seen.includes(item) && seen.push(item) > 0); }"],
      ["empty local array", "kept", "some", "export function unique(items: { id: string }[]): unknown[] { const kept: { id: string }[] = []; for (const item of items) { if (!kept.some((row) => row.id === item.id)) kept.push(item); } return kept; }"],
      ["untyped empty local array", "kept", "includes", "export function unique(items: string[]): unknown[] { const kept = []; for (const item of items) { if (!kept.includes(item)) kept.push(item); } return kept; }"],
      ["two keys", "merged", "some", "interface Row { id: string; lang: string } export function merge(items: Row[], merged: Row[]): void { for (const item of items) { if (!merged.some((row) => row.id === item.id && row.lang === item.lang)) merged.push(item); } }"],
      ["class member", "this.rows", "find", "export class Totals { private rows: { id: string; n: number }[] = []; add(items: { id: string }[]): void { for (const item of items) { const row = this.rows.find(({ id }) => id === item.id); if (row) row.n += 1; else this.rows.push({ id: item.id, n: 1 }); } } }"],
      ["reduce accumulator", "acc", "find", "export function totals(rows: { kind: string; n: number }[]) { return rows.reduce<{ kind: string; total: number }[]>((acc, row) => { const known = acc.find((entry) => entry.kind === row.kind); if (known) known.total += row.n; else acc.push({ kind: row.kind, total: row.n }); return acc; }, []); }"],
      ["typed reduce accumulator field", "acc.ids", "includes", "export function ids(rows: string[]) { return rows.reduce((acc: { ids: string[] }, row) => { if (!acc.ids.includes(row)) acc.ids.push(row); return acc; }, { ids: [] }); }"],
      ["worklist", "closure", "includes", "export function reach(start: string, next: Map<string, string[]>): string[] { const closure = [start]; for (const current of closure) { for (const step of next.get(current) ?? []) { if (!closure.includes(step)) closure.push(step); } } return closure; }"],
    ] as const).map(([name, array, method, code]) => ({
      name: `array that the loop changes: ${name}`,
      code,
      output: null,
      errors: [{ messageId: "quadraticChangingLookup", data: { method, name: array } }],
    })),
    ...[
      ["loop", "const filled = ['a']; for (const row of rows) filled.push(row);"],
      ["spread", "const filled = ['a']; filled.push(...rows);"],
    ].map(([name, setup]) => ({
      name: `literal array filled by an earlier ${name} is not small`,
      code: `export function late(items: string[], rows: string[]): string[] { ${setup} return items.filter((item) => filled.includes(item)); }`,
      output: `export function late(items: string[], rows: string[]): string[] { ${setup} const filledSet = new Set(filled); return items.filter((item) => filledSet.has(item)); }`,
      errors: [{ messageId: "quadraticIncludes" as const }],
    })),
    {
      name: "Set filled by an earlier callback is not a small outer iterable",
      code: "export function late(rows: string[]): number[] { const seen = new Set<string>(); rows.forEach((row) => seen.add(row)); const out: number[] = []; for (const key of seen) out.push(rows.indexOf(key)); return out; }",
      errors: [{ messageId: "quadraticIndexOf" }],
    },
    {
      name: "sort in the loop header and writes to element fields leave the array's index valid",
      code: "export function parents(rows: { id: string; parent: string; order: number }[]): unknown[] { const out: unknown[] = []; let order = 0; for (const row of rows.sort()) { rows[order]!.order = order; order += 1; out.push(rows.find((other) => other.id === row.parent)); } return out; }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "readonly array includes inside filter callback",
      code: INCLUDES_EXAMPLE,
      output: INCLUDES_FIXED,
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "member array includes inside for-of loop",
      code: "export function collect(items: { orgId: string }[], config: { organizationIds: string[] }): string[] { const out: string[] = []; for (const item of items) { if (config.organizationIds.includes(item.orgId)) out.push(item.orgId); } return out; }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "array indexOf inside for-of loop",
      code: "export function positions(items: string[], ordered: string[]): number[] { const out: number[] = []; for (const item of items) { out.push(ordered.indexOf(item)); } return out; }",
      errors: [{ messageId: "quadraticIndexOf" }],
    },
    {
      name: "array lastIndexOf inside map callback",
      code: "export function lastPositions(items: string[], ordered: string[]): number[] { return items.map((item) => ordered.lastIndexOf(item)); }",
      errors: [{ messageId: "quadraticIndexOf" }],
    },
    {
      name: "array find key lookup inside for-of loop",
      code: "export function reasons(uploaded: { id: string }[], held: { id: string; reason: string }[]): (string | undefined)[] { const out: (string | undefined)[] = []; for (const prior of uploaded) { const match = held.find((row) => row.id === prior.id); out.push(match?.reason); } return out; }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "array find inside map callback",
      code: "export function join(ids: string[], records: { id: string; name: string }[]): (string | undefined)[] { return ids.map((id) => records.find((record) => record.id === id)?.name); }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "array findIndex inside map callback",
      code: "export function indices(emails: string[], ordered: { email: string }[]): number[] { return emails.map((email) => ordered.findIndex((entry) => entry.email === email)); }",
      errors: [{ messageId: "quadraticFindIndex" }],
    },
    {
      name: "array findLast and findLastIndex inside map callback",
      code: "export function latest(ids: string[], records: { id: string }[]): number[] { return ids.map((id) => (records.findLast((r) => r.id === id) ? records.findLastIndex((r) => r.id === id) : -1)); }",
      errors: [{ messageId: "quadraticFind" }, { messageId: "quadraticFindIndex" }],
    },
    {
      name: "array some key lookup inside filter callback",
      code: "export function missing(items: { id: string }[], other: { id: string }[]): { id: string }[] { return items.filter((item) => !other.some((candidate) => candidate.id === item.id)); }",
      errors: [{ messageId: "quadraticSome" }],
    },
    {
      name: "array filter key lookup inside map callback",
      code: "export function buckets(groups: { id: string }[], records: { groupId: string }[]): { groupId: string }[][] { return groups.map((group) => records.filter((record) => record.groupId === group.id)); }",
      errors: [{ messageId: "quadraticFilter" }],
    },
    {
      name: "array filter on a key with a literal fallback inside map callback",
      code: "export function buckets(keys: readonly string[], rows: readonly { id?: string }[]): { id?: string }[][] { return keys.map((key) => rows.filter((row) => (row.id ?? \"?\") === key)); }",
      errors: [{ messageId: "quadraticFilter" }],
    },
    {
      name: "reversed block-return find on a destructured key with a literal fallback inside for-of loop",
      code: "export function pick(keys: readonly string[], rows: readonly { id?: string }[]): ({ id?: string } | undefined)[] { const out: ({ id?: string } | undefined)[] = []; for (const key of keys) { out.push(rows.find(({ id }) => { return key === (id ?? ``); })); } return out; }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "optional chaining on receiver and outer iterable",
      code: "export function optionalJoin(items: string[] | undefined, allowed: string[] | undefined): (boolean | undefined)[] | undefined { return items?.map((item) => allowed?.includes(item)); }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "findLast as outer iteration callback",
      code: "export function lastAllowed(items: { name: string }[], names: readonly string[]): { name: string } | undefined { return items.findLast((item) => names.includes(item.name)); }",
      output: "export function lastAllowed(items: { name: string }[], names: readonly string[]): { name: string } | undefined { const namesSet = new Set(names); return items.findLast((item) => namesSet.has(item.name)); }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "findLastIndex as outer iteration callback",
      code: "export function lastAllowedIndex(items: { name: string }[], names: readonly string[]): number { return items.findLastIndex((item) => names.includes(item.name)); }",
      output: "export function lastAllowedIndex(items: { name: string }[], names: readonly string[]): number { const namesSet = new Set(names); return items.findLastIndex((item) => namesSet.has(item.name)); }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "composite keys emit one message for each lookup method",
      code: "export function join(items: { id: string; lang: string }[], rows: { id: string; lang: string }[]): unknown[] { return items.map((item) => [rows.find((row) => row.id === item.id && row.lang === item.lang), rows.findIndex((row) => row.id === item.id && item.lang === row.lang), rows.some(({ id, lang }) => id === item.id && lang === item.lang), rows.filter((row) => { return row.id === item.id && row.lang === item.lang; })]); }",
      errors: ["find", "findIndex", "some", "filter"].map((method) => ({
        messageId: method === "findIndex" ? "quadraticCompositeIndex" : "quadraticCompositeLookup",
        data: { method, name: "rows" },
      })),
    },
    {
      name: "pivot cell filter with one outer key and one inner key",
      code: "export function pivot(models: string[], pads: number[], rows: { model: string; pad: number }[]): number[][] { return models.map((model) => pads.map((pad) => rows.filter((row) => row.model === model && row.pad === pad).length)); }",
      errors: [{ messageId: "quadraticCompositeLookup" }],
    },
    {
      name: "destructured and nested destructured predicate parameters",
      code: "export function lookup(ids: string[], records: { id: string; meta: { key: string } }[]): boolean[] { return ids.map((target) => records.some(({ id }) => id === target) && records.some(({ meta: { key } }) => key === target)); }",
      errors: [{ messageId: "quadraticSome" }, { messageId: "quadraticSome" }],
    },
    {
      name: "static computed string property access on predicate parameter",
      code: "export function lookupByKey(ids: string[], records: { user_id: string }[]): ({ user_id: string } | undefined)[] { return ids.map((id) => records.find((row) => row['user_id'] === id)); }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "this.prop receiver in class method",
      code: "export class Directory { private items: { id: string; parentId: string }[] = []; resolve(): ({ id: string; parentId: string } | undefined)[] { return this.items.map((item) => this.items.find((entry) => entry.id === item.parentId)); } }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "open tuple receiver flagged",
      code: "export function checkOpenTuple(items: string[], allowed: [string, ...string[]]): string[] { return items.filter((item) => allowed.includes(item)); }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "large fixed-length tuple receiver over limit flagged",
      code: "export function checkLargeTuple(items: string[], allowed: readonly ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i']): string[] { return items.filter((item) => allowed.includes(item)); }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "non-computed member property sharing parameter name is still flagged",
      code: "export function lookupContext(contexts: { row: string }[], records: { id: string }[]): ({ id: string } | undefined)[] { return contexts.map((context) => records.find((row) => row.id === context.row)); }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "loop-invariant literal and outer identifier keys emit invariant message",
      code: "export function renderRows(rows: string[], columns: { id: string }[], flags: string[], mode: string): boolean[] { return rows.map(() => columns.find((col) => col.id === 'actions') !== undefined && flags.includes(mode)); }",
      errors: [{ messageId: "quadraticInvariantLookup" }, { messageId: "quadraticInvariantLookup" }],
    },
    {
      name: "loop-varying fromIndex keeps quadraticIncludes instead of invariant message",
      code: "export function scanFrom(items: string[], flags: string[]): boolean[] { const out: boolean[] = []; for (let i = 0; i < items.length; i += 1) { out.push(flags.includes('mode', i)); } return out; }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "loop with a large named const bound still reports",
      code: "const TICKS = 20; export function buildTicks(labels: string[], allowed: string[]): string[] { const out: string[] = []; for (let i = 0; i < TICKS; i += 1) { const label = labels[i] ?? ''; if (allowed.includes(label)) out.push(label); } return out; }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "Array.from with iterator, dynamic key, or __proto__ still reports",
      code: "export function scan(meetings: string[], raw: string[], key: string) { const a = Array.from({ length: 2, *[Symbol.iterator]() { yield* raw; } }); const b = Array.from({ length: 2, [key]: 1000 }, (_, i) => String(i)); const proto = { *[Symbol.iterator]() { yield* raw; } }; const c = Array.from({ length: 2, __proto__: proto }); return [meetings.filter((m) => a.includes(m)), meetings.filter((m) => b.includes(m)), meetings.filter((m) => c.includes(m))]; }",
      output: "export function scan(meetings: string[], raw: string[], key: string) { const a = Array.from({ length: 2, *[Symbol.iterator]() { yield* raw; } }); const b = Array.from({ length: 2, [key]: 1000 }, (_, i) => String(i)); const proto = { *[Symbol.iterator]() { yield* raw; } }; const c = Array.from({ length: 2, __proto__: proto }); const aSet = new Set(a); return [meetings.filter((m) => aSet.has(m)), meetings.filter((m) => b.includes(m)), meetings.filter((m) => c.includes(m))]; }",
      errors: [{ messageId: "quadraticIncludes" }, { messageId: "quadraticIncludes" }, { messageId: "quadraticIncludes" }],
    },
    {
      name: "Array.from with large length and large slice still report",
      code: "const DAYS = 30; export function scan(meetings: { date: string }[], raw: string[], allowed: string[]): boolean[] { const dates = Array.from({ length: DAYS }, (_, i) => String(i)); const a = meetings.map((m) => dates.includes(m.date)); const b = raw.slice(0, 20).map((item) => allowed.includes(item)); return [...a, ...b]; }",
      output: "const DAYS = 30; export function scan(meetings: { date: string }[], raw: string[], allowed: string[]): boolean[] { const dates = Array.from({ length: DAYS }, (_, i) => String(i)); const datesSet = new Set(dates); const a = meetings.map((m) => datesSet.has(m.date)); const allowedSet = new Set(allowed); const b = raw.slice(0, 20).map((item) => allowedSet.has(item)); return [...a, ...b]; }",
      errors: [{ messageId: "quadraticIncludes" }, { messageId: "quadraticIncludes" }],
    },
    {
      name: "conditional slice and loop bounds with large, wide-span, dynamic, fractional, negative, or zero-step branches still report",
      code: "export function preview(raw: string[], allowed: string[], cond: boolean, n: number): unknown[] { const a = raw.slice(0, cond ? 20 : 3).map((x) => allowed.includes(x)); const b = raw.slice(cond ? 0 : 5, 10).map((x) => allowed.includes(x)); const c = raw.slice(0, cond ? 4 : n).map((x) => allowed.includes(x)); const d = raw.slice(0, cond ? 4 : 3.5).map((x) => allowed.includes(x)); const e = raw.slice(0, cond ? 4 : -1).map((x) => allowed.includes(x)); let hits = 0; for (let i = 0; i < (cond ? 4 : 20); i += 1) { if (allowed.includes(raw[i] ?? '')) hits += 1; } for (let j = 0; j < 4; j += (cond ? 1 : 0)) { if (allowed.includes(raw[j] ?? '')) hits += 1; } return [a, b, c, d, e, hits]; }",
      output: "export function preview(raw: string[], allowed: string[], cond: boolean, n: number): unknown[] { const allowedSet = new Set(allowed); const a = raw.slice(0, cond ? 20 : 3).map((x) => allowedSet.has(x)); const b = raw.slice(cond ? 0 : 5, 10).map((x) => allowed.includes(x)); const c = raw.slice(0, cond ? 4 : n).map((x) => allowed.includes(x)); const d = raw.slice(0, cond ? 4 : 3.5).map((x) => allowed.includes(x)); const e = raw.slice(0, cond ? 4 : -1).map((x) => allowed.includes(x)); let hits = 0; for (let i = 0; i < (cond ? 4 : 20); i += 1) { if (allowed.includes(raw[i] ?? '')) hits += 1; } for (let j = 0; j < 4; j += (cond ? 1 : 0)) { if (allowed.includes(raw[j] ?? '')) hits += 1; } return [a, b, c, d, e, hits]; }",
      errors: Array.from({ length: 7 }, () => ({ messageId: "quadraticIncludes" as const })),
    },
    {
      name: "loop with a reassigned let bound still reports",
      code: "export function buildTicks(labels: string[], allowed: string[], n: number): string[] { let limit = 4; limit = n; const out: string[] = []; for (let i = 0; i < limit; i += 1) { const label = labels[i] ?? ''; if (allowed.includes(label)) out.push(label); } return out; }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "loop with fractional bound or fractional step still reports",
      code: "const PI = 3.14; const TICKS = 4; export function sample(allowed: string[], f: (x: number) => string): number[] { const out: number[] = []; for (let a = 0; a < PI; a += 0.01) { if (allowed.includes(f(a))) out.push(a); } for (let b = 0; b < TICKS; b += 0.01) { if (allowed.includes(f(b))) out.push(b); } return out; }",
      errors: [{ messageId: "quadraticIncludes" }, { messageId: "quadraticIncludes" }],
    },
    {
      name: "loop with negative start or decrementing step still reports",
      code: "const TICKS = 4; export function scan(allowed: string[], f: (x: number) => string, done: () => boolean): number[] { const out: number[] = []; for (let i = -1000; i < TICKS; i += 1) { if (allowed.includes(f(i))) out.push(i); } for (let j = 0; j < TICKS; j -= 1) { if (allowed.includes(f(j))) out.push(j); if (done()) break; } return out; }",
      errors: [{ messageId: "quadraticIncludes" }, { messageId: "quadraticIncludes" }],
    },
    {
      name: "if test returning on match still iterates on non-match",
      code: "export function hasAny(items: string[], allowed: string[]): boolean { for (const item of items) { if (allowed.includes(item)) return true; } return false; }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "continue path between lookup and return still iterates",
      code: "export function findFirstValid(items: string[], records: { id: string }[]): { id: string } | null { for (const item of items) { const hit = records.find((r) => r.id === item); if (!hit) continue; return hit; } return null; }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "if test continuing on match before return still iterates",
      code: "export function findFirstMissing(items: string[], allowed: string[]): string | null { for (const item of items) { if (allowed.includes(item)) { continue; } return item; } return null; }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "unlabeled break inside switch only exits switch, not enclosing loop",
      code: "export function collectCases(items: { kind: string; id: string }[], records: { id: string }[]): ({ id: string } | undefined)[] { const out: ({ id: string } | undefined)[] = []; for (const item of items) { switch (item.kind) { case 'a': { out.push(records.find((r) => r.id === item.id)); break; } } } return out; }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "try-catch where catch does not exit loop still iterates",
      code: "export function tryFind(items: string[], records: { id: string }[]): { id: string } | null { for (const item of items) { try { const hit = records.find((r) => r.id === item); if (hit === undefined) throw new Error('miss'); return hit; } catch { /* retry next item */ } } return null; }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "reported on the lookup call line so next-line suppression targets it (Oxlint RuleTester ignores disable directives)",
      code: [
        "export function filterAllowed(items: readonly string[], allowed: readonly string[]): string[] {",
        "  // eslint-disable-next-line @sarj/no-quadratic-lookup-in-loop -- bounded in caller",
        "  return items.filter((item) => allowed.includes(item));",
        "}",
      ].join("\n"),
      errors: [{ messageId: "quadraticIncludes", line: 3 }],
    },
    {
      name: "Array.from, Map.groupBy, and Object.groupBy iteration callbacks with linear lookups",
      code: [
        "export function groupAndMap(items: { id: string; groupId: string }[], allowed: readonly string[], groups: { id: string; name: string }[]) {",
        "  const mapped = Array.from(items, (item) => allowed.includes(item.id));",
        "  const byMap = Map.groupBy(items, (item) => groups.find((group) => Object.is(group.id, item.groupId))?.name ?? 'none');",
        "  const byObj = Object.groupBy(items, (item) => groups.some((group) => group.id === item.groupId) ? 'known' : 'unknown');",
        "  return { mapped, byMap, byObj };",
        "}",
      ].join("\n"),
      errors: [{ messageId: "quadraticIncludes" }, { messageId: "quadraticFind" }, { messageId: "quadraticSome" }],
    },
    {
      name: "sort and toSorted comparator callbacks with linear lookups report",
      code: [
        "export function orderItems(items: { id: string }[], order: readonly string[], pinned: readonly string[]) {",
        "  const a = items.sort((x, y) => order.indexOf(x.id) - order.indexOf(y.id));",
        "  const b = items.toSorted((x, y) => order.indexOf(x.id) - order.indexOf(y.id));",
        "  const c = items.toSorted((x, y) => Number(pinned.includes(y.id)) - Number(pinned.includes(x.id)));",
        "  return { a, b, c };",
        "}",
      ].join("\n"),
      output: null,
      errors: [
        { messageId: "quadraticIndexOf" },
        { messageId: "quadraticIndexOf" },
        { messageId: "quadraticIndexOf" },
        { messageId: "quadraticIndexOf" },
        { messageId: "quadraticIncludes" },
        { messageId: "quadraticIncludes" },
      ],
    },
    {
      name: "forward-referenced large, let, grown, top-level eager, or block-local arrays still report",
      code: [
        "export function large(items: string[]) { return items.filter((item) => NINE.includes(item)); }",
        "const NINE = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i'] as const;",
        "export function mutable(items: string[]) { return items.filter((item) => LET_LIST.includes(item)); }",
        "let LET_LIST = ['a', 'b'];",
        "export function grown(items: string[], extra: string[]) { for (const x of extra) GROWN.push(x); return items.filter((item) => GROWN.includes(item)); }",
        "const GROWN = ['a', 'b'];",
        "export function blockLocal(items: string[]) { const run = () => LOCAL.map((k) => items.includes(k)); const LOCAL = ['a', 'b']; return run(); }",
        "declare const TOP_ITEMS: string[];",
        "export const EAGER = TOP_LIST.map((k) => TOP_ITEMS.includes(k));",
        "const TOP_LIST: readonly string[] = ['a', 'b'];",
        "export const EAGER_FILTER = TOP_ITEMS.filter((x) => TOP_SMALL.includes(x));",
        "export const EAGER_SORT = TOP_ITEMS.toSorted((a, b) => TOP_SMALL.indexOf(a) - TOP_SMALL.indexOf(b));",
        "export const EAGER_IIFE = (() => TOP_ITEMS.filter((x) => TOP_SMALL.includes(x)))();",
        "const TOP_SMALL: readonly string[] = ['a', 'b', 'c'];",
      ].join("\n"),
      errors: [
        { messageId: "quadraticIncludes" },
        { messageId: "quadraticIncludes" },
        { messageId: "quadraticIncludes" },
        { messageId: "quadraticIncludes" },
        { messageId: "quadraticIncludes" },
        { messageId: "quadraticIncludes" },
        { messageId: "quadraticIndexOf" },
        { messageId: "quadraticIndexOf" },
        { messageId: "quadraticIncludes" },
      ],
    },
    {
      name: "local fake ZodEnum class with .options still reports",
      code: "class ZodEnum { options: ('a' | 'b')[] = []; } const fake = new ZodEnum(); export function pick(rows: { k: string }[]) { return fake.options.map((k) => rows.find((r) => r.k === k)); }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "same-file z.enum().options over nine items still reports",
      code: "import { z } from 'zod'; const BigSchema = z.enum(['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i']); export function match(rows: { key: string }[]) { return BigSchema.options.map((k) => rows.find((r) => r.key === k)); }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "changing-array loops with oversized, bypassed, nested, wrong-op, wrong-receiver, dynamic, else, or non-exiting guards still report",
      code: [
        "declare function log(): void;",
        "export function unbounded(items: string[], other: string[], limit: number, flag: boolean) {",
        "  const a: string[] = [];",
        "  for (const x of items) { if (a.length >= 9) break; if (!a.includes(x)) a.push(x); }",
        "  const b: string[] = [];",
        "  for (const x of items) { if (b.length > 8) break; if (!b.includes(x)) b.push(x); }",
        "  const c: string[] = [];",
        "  for (const x of items) { if (c.includes(x)) continue; c.push(x); if (c.length >= 8) break; }",
        "  const d: string[] = [];",
        "  for (const x of items) { if (flag) { if (d.length >= 8) break; } if (!d.includes(x)) d.push(x); }",
        "  const e: string[] = [];",
        "  for (const x of items) { if (e.length <= 8) break; if (!e.includes(x)) e.push(x); }",
        "  const f: string[] = [];",
        "  for (const x of items) { if (other.length >= 8) break; if (!f.includes(x)) f.push(x); }",
        "  const g: string[] = [];",
        "  for (const x of items) { if (g.length >= limit) break; if (!g.includes(x)) g.push(x); }",
        "  const h: string[] = [];",
        "  for (const x of items) { if (h.length >= 8) break; else log(); if (!h.includes(x)) h.push(x); }",
        "  const k: string[] = [];",
        "  for (const x of items) { if (k.length >= 8) log(); if (!k.includes(x)) k.push(x); }",
        "  const m: string[] = [];",
        "  for (const x of items) { if (8 < m.length) break; if (!m.includes(x)) m.push(x); }",
        "  return { a, b, c, d, e, f, g, h, k, m };",
        "}",
      ].join("\n"),
      errors: Array.from({ length: 10 }, () => ({ messageId: "quadraticChangingLookup" as const })),
    },
  ],
}));

const IMPORT_TESTER = new RuleTester({
  eslintCompat: true,
  cwd: join(import.meta.dirname, "..", "fixtures", "fixed-lists"),
  languageOptions: { parserOptions: { lang: "ts" } },
});

const named = (list: string, from = "./lists"): string =>
  `import { ${list} as list } from "${from}"; export const names = (ids: readonly string[]) => ids.map((id) => list.find((city) => city.id === id)?.name);`;

IMPORT_TESTER.run("no-quadratic-lookup-in-loop on imported lists", rule, typed({
  valid: [
    { name: "a short list of another module", code: named("CITIES") },
    { name: "a short list behind type wrappers", code: named("WRAPPED") },
    { name: "a list of exactly eight", code: named("EIGHT") },
    { name: "a short list behind a re-export", code: named("TOWNS", "./index") },
    {
      name: "a short imported list as the outer iterable",
      code: 'import { CITIES } from "./lists"; export const counts = (rows: readonly { city: string }[]) => CITIES.map((city) => rows.filter((row) => row.city === city.id).length);',
    },
    {
      name: "an imported list mapped from a short const array as the outer iterable",
      code: 'import { PRIORITY_KEYS } from "./lists"; export const counts = (rows: readonly { priority: string }[]) => PRIORITY_KEYS.map((key) => rows.filter((row) => row.priority === key).length);',
    },
    {
      name: "an imported list filtered and mapped from a short const array",
      code: 'import { FILTERED_KEYS } from "./lists"; export const counts = (rows: readonly { priority: string }[]) => FILTERED_KEYS.map((key) => rows.filter((row) => row.priority === key).length);',
    },
    {
      name: "an imported list mapped from a short const array as the receiver",
      code: 'import { PRIORITY_KEYS } from "./lists"; export const keep = (rows: readonly { priority: string }[]) => rows.filter((row) => PRIORITY_KEYS.includes(row.priority));',
    },
    {
      name: "a local list mapped from a short imported list as the outer iterable",
      code: 'import { CITIES } from "./lists"; const CITY_IDS = CITIES.map((city) => city.id); export const counts = (rows: readonly { city: string }[]) => CITY_IDS.map((id) => rows.filter((row) => row.city === id).length);',
    },
    {
      name: "an imported Zod enum's .options as the outer iterable",
      code: 'import { StatusSchema } from "./lists"; export const criteriaFrom = (answers: readonly { key: string }[]) => StatusSchema.options.map((key) => answers.find((answer) => answer.key === key));',
    },
    {
      name: "an imported list mapped from a re-aliased Zod enum's .options as the receiver",
      code: 'import { STATUS_OPTIONS } from "./lists"; export const pick = (rules: readonly { when: string }[]) => rules.map((rule) => STATUS_OPTIONS.filter((option) => option.key === rule.when));',
    },
    {
      name: "an imported Zod enum backed by a short const array",
      code: 'import { ConstValuesEnumSchema } from "./lists"; export const pick = (rows: readonly { k: string }[]) => ConstValuesEnumSchema.options.map((k) => rows.find((row) => row.k === k));',
    },
    {
      name: "an imported list mapped from an ambient ZodEnum declaration's .options",
      code: 'import { AMBIENT_OPTIONS } from "./lists"; export const pick = (rules: readonly { when: string }[]) => rules.map((rule) => AMBIENT_OPTIONS.filter((option) => option.key === rule.when));',
    },
  ],
  invalid: [
    { name: "a list of nine", code: named("NINE"), errors: [{ messageId: "quadraticFind" }] },
    { name: "a short list that spreads another", code: named("SPREAD"), errors: [{ messageId: "quadraticFind" }] },
    { name: "a list that its module fills", code: named("GROWN"), errors: [{ messageId: "quadraticFind" }] },
    { name: "an empty list, which something else must fill", code: named("EMPTY"), errors: [{ messageId: "quadraticFind" }] },
    { name: "a list read from data", code: named("LOADED"), errors: [{ messageId: "quadraticFind" }] },
    { name: "a variable that its module replaces", code: named("reassigned"), errors: [{ messageId: "quadraticFind" }] },
    {
      name: "a short list that the importing module fills",
      code: `${named("CITIES")} export const add = (id: string) => list.push({ id, name: id });`,
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "an imported list mapped from a nine-element array",
      code: 'import { LONG_KEYS } from "./lists"; export const counts = (rows: readonly { city: string }[]) => LONG_KEYS.map((key) => rows.filter((row) => row.city === key).length);',
      errors: [{ messageId: "quadraticFilter" }],
    },
    {
      name: "an imported list expanded with flatMap from a short array",
      code: 'import { EXPANDED_KEYS } from "./lists"; export const counts = (rows: readonly { city: string }[]) => EXPANDED_KEYS.map((key) => rows.filter((row) => row.city === key).length);',
      errors: [{ messageId: "quadraticFilter" }],
    },
    {
      name: "an imported list mapped from a grown array",
      code: 'import { GROWN_KEYS } from "./lists"; export const counts = (rows: readonly { city: string }[]) => GROWN_KEYS.map((key) => rows.filter((row) => row.city === key).length);',
      errors: [{ messageId: "quadraticFilter" }],
    },
    {
      name: "an imported mapped list that its module mutates",
      code: 'import { MUTATED_KEYS } from "./lists"; export const counts = (rows: readonly { city: string }[]) => MUTATED_KEYS.map((key) => rows.filter((row) => row.city === key).length);',
      errors: [{ messageId: "quadraticFilter" }],
    },
    {
      name: "an imported list mapped from a let binding",
      code: 'import { REASSIGNED_KEYS } from "./lists"; export const counts = (rows: readonly { city: string }[]) => REASSIGNED_KEYS.map((key) => rows.filter((row) => row.city === key).length);',
      errors: [{ messageId: "quadraticFilter" }],
    },
    {
      name: "a local list mapped from an imported list that the importing module fills",
      code: 'import { CITIES } from "./lists"; const CITY_IDS = CITIES.map((city) => city.id); export const add = (id: string) => CITIES.push({ id, name: id }); export const counts = (rows: readonly { city: string }[]) => CITY_IDS.map((id) => rows.filter((row) => row.city === id).length);',
      errors: [{ messageId: "quadraticFilter" }],
    },
    {
      name: "an imported nine-item Zod enum's .options still reports",
      code: 'import { WideEnumSchema } from "./lists"; export const criteriaFrom = (answers: readonly { key: string }[]) => WideEnumSchema.options.map((key) => answers.find((answer) => answer.key === key));',
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "an imported list mapped from a nine-item Zod enum still reports",
      code: 'import { WIDE_STATUS_OPTIONS } from "./lists"; export const pick = (rules: readonly { when: string }[]) => rules.map((rule) => WIDE_STATUS_OPTIONS.filter((option) => option.key === rule.when));',
      errors: [{ messageId: "quadraticFilter" }],
    },
    {
      name: "an imported list mapped from an ambient nine-item ZodEnum still reports",
      code: 'import { WIDE_AMBIENT_OPTIONS } from "./lists"; export const pick = (rules: readonly { when: string }[]) => rules.map((rule) => WIDE_AMBIENT_OPTIONS.filter((option) => option.key === rule.when));',
      errors: [{ messageId: "quadraticFilter" }],
    },
    {
      name: "an imported list mapped from a non-Zod .options object still reports",
      code: 'import { NOT_ZOD_OPTIONS } from "./lists"; export const pick = (rules: readonly { when: string }[]) => rules.map((rule) => NOT_ZOD_OPTIONS.filter((option) => option.key === rule.when));',
      errors: [{ messageId: "quadraticFilter" }],
    },
    {
      name: "an imported mutable let Zod enum's .options still reports",
      code: 'import { mutableEnumSchema } from "./lists"; export const criteriaFrom = (answers: readonly { key: string }[]) => mutableEnumSchema.options.map((key) => answers.find((answer) => answer.key === key));',
      errors: [{ messageId: "quadraticFind" }],
    },
  ],
}));

const PLAN = 'type Plan = "free" | "pro" | "team";';
const WIDE = `type Plan = ${Array.from({ length: 9 }, (_, index) => `"p${String(index)}"`).join(" | ")};`;
const allowed = (type: string, method = "includes"): string =>
  `export const shown = (rows: readonly { plan: Plan }[], allowed: ${type}) => rows.filter((row) => allowed.${method}(row.plan));`;

TYPED_TESTER.run("no-quadratic-lookup-in-loop on lists of a few literals", rule, typed({
  valid: [
    { name: "a list of a union of three", code: `${PLAN} ${allowed("readonly Plan[]")}` },
    { name: "a nullable list of a union of three", code: `${PLAN} ${allowed("Plan[] | undefined").replace("allowed.includes", "allowed?.includes")}` },
    { name: "a list of a union of numbers", code: 'type Plan = 1 | 2 | 3; ' + allowed("readonly Plan[]", "indexOf") },
    { name: "the predicate form", code: `${PLAN} export const known = (names: readonly string[], all: readonly Plan[]) => names.filter((name) => all.some((plan) => plan === name));` },
  ],
  invalid: [
    { name: "a union of nine", code: `${WIDE} ${allowed("readonly Plan[]")}`, errors: [{ messageId: "quadraticIncludes" }] },
    { name: "open texts", code: `type Plan = string; ${allowed("readonly Plan[]")}`, errors: [{ messageId: "quadraticIncludes" }] },
    {
      name: "a union with one open member",
      code: "type Plan = `p${string}` | 1; " + allowed("readonly Plan[]"),
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "counting the repeats of a literal",
      code: `${PLAN} export const counts = (plans: readonly Plan[], rows: readonly { plan: Plan }[]) => rows.map((row) => plans.filter((plan) => plan === row.plan).length);`,
      errors: [{ messageId: "quadraticFilter" }],
    },
    {
      name: "the last place of a literal",
      code: `${PLAN} ${allowed("readonly Plan[]", "lastIndexOf")}`,
      errors: [{ messageId: "quadraticIndexOf" }],
    },
    {
      name: "a column of a long list",
      code: `${PLAN} export function unused(all: readonly Plan[], rows: readonly { plan: Plan }[]) { const used = rows.map((row) => row.plan); return all.filter((plan) => !used.includes(plan)); }`,
      output: `${PLAN} export function unused(all: readonly Plan[], rows: readonly { plan: Plan }[]) { const used = rows.map((row) => row.plan); const usedSet = new Set(used); return all.filter((plan) => !usedSet.has(plan)); }`,
      errors: [{ messageId: "quadraticIncludes" }],
    },
  ],
}));
