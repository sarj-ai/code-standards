import { join } from "node:path";

import { RuleTester } from "oxlint/plugins-dev";
import { describe, it } from "vitest";

import rule from "../../src/rules/no-growing-array-spread-in-loop.js";

RuleTester.describe = describe;
RuleTester.it = it;
RuleTester.itOnly = it.only;

const COPY_PREFIX_EXAMPLE =
  "export function collect(input: string[]) { let rows: string[] = []; for (const row of input) { rows = [...rows, row]; } return rows; }";
const APPEND_ROWS_EXAMPLE =
  "export function collect(input: string[]) { const rows: string[] = []; for (const row of input) { rows.push(row); } return rows; }";
const COPY_BATCH_EXAMPLE =
  "function collect(input: string[], extra: string) { let rows: string[] = []; for (const row of input) { const batch: readonly [string, string] = [row, extra]; rows = [...rows, ...batch]; } return rows; }";

const TESTER = new RuleTester({
  eslintCompat: true,
  languageOptions: { parserOptions: { lang: "ts" } },
});

TESTER.run("no-growing-array-spread-in-loop without types", rule, {
  valid: [
    { code: COPY_PREFIX_EXAMPLE, settings: { sarj: { typeAware: false } } },
    { code: COPY_BATCH_EXAMPLE, settings: { sarj: { typeAware: false } } },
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

TYPED_TESTER.run("no-growing-array-spread-in-loop", rule, typed({
  valid: [
    APPEND_ROWS_EXAMPLE,
    "function collect(input: string[]) { for (const row of input) { let rows: string[] = []; rows = [...rows, row]; } }",
    "function collect(input: string[]) { let rows: string[] = []; for (const row of input) { rows = []; rows = [...rows, row]; } return rows; }",
    "function collect(input: string[]) { let rows: string[] = []; const snapshots: string[][] = []; for (const row of input) { snapshots.push(rows); rows = [...rows, row]; } return rows; }",
    "function collect(input: string[], passes: string[]) { let rows: string[] = []; const snapshots: string[][] = []; for (const pass of passes) { for (const row of input) { rows = [...rows, row]; } snapshots.push(rows); } return snapshots; }",
    "function collect(input: string[]) { let rows: string[] = []; observe(rows); for (const row of input) { rows = [...rows, row]; } return rows; }",
    "function collect(input: string[]) { let rows: string[] = []; for (const row of input) { rows = rows.concat(row); } return rows; }",
    "function collect(input: string[]) { let rows: string[] = []; for (const row of input) { rows = [...rows, row]; break; } return rows; }",
    "function collect() { let rows: string[] = []; for (const row of ['only']) { rows = [...rows, row]; } return rows; }",
    "function collect(input: string[]) { let rows: string[] = []; for (const row of input) { rows = [...rows, ...input]; } return rows; }",
    "function collect(input: string[]) { let rows: string[] = []; const read = () => rows; for (const row of input) { rows = [...rows, row]; } return read; }",
    "export let rows: string[] = []; declare const input: string[]; for (const row of input) { rows = [...rows, row]; }",
    "let rows: string[] = []; declare const input: string[]; for (const row of input) { rows = [...rows, row]; } export { rows };",
    {
      filename: "generated.ts",
      code: "// @generated\nfunction collect(input: string[]) { let rows: string[] = []; for (const row of input) { rows = [...rows, row]; } return rows; }",
    },
  ],
  invalid: [
    {
      code: COPY_PREFIX_EXAMPLE,
      output: null,
      errors: [{ messageId: "copy" }],
    },
    {
      code: "function collect(input: string[]) { let rows: string[] = []; for (const row of input) rows = [...rows, row]; return rows; }",
      output: null,
      errors: [{ messageId: "copy" }],
    },
  ],
}));

TYPED_TESTER.run("no-growing-array-spread-in-loop with local batches", rule, typed({
  valid: [
    {
      name: "appends the batch in place",
      code: "function collect(input: string[], extra: string) { const rows: string[] = []; for (const row of input) { const batch = [row, extra] as const; rows.push(...batch); } return rows; }",
    },
    {
      name: "leaves inline literal spreads to Unicorn",
      code: "function collect(input: string[]) { let rows: string[] = []; for (const row of input) { rows = [...rows, ...[row]]; } return rows; }",
    },
    {
      name: "preserves retained snapshots",
      code: "function collect(input: string[]) { let rows: string[] = []; const snapshots: string[][] = []; for (const row of input) { const batch = [row, row.trim()]; snapshots.push(rows); rows = [...rows, ...batch]; } return snapshots; }",
    },
    {
      name: "skips batches that can be empty",
      code: "function collect(input: string[]) { let rows: string[] = []; const batch: readonly [] = []; for (const row of input) rows = [...rows, ...batch]; return rows; }",
    },
    {
      name: "skips batches materialized from unknown iterables",
      code: "function collect(input: string[], expand: (row: string) => Iterable<string>) { let rows: string[] = []; for (const row of input) { const batch = [...expand(row)]; rows = [...rows, ...batch]; } return rows; }",
    },
    {
      name: "skips mutated batch bindings",
      code: "function collect(input: string[], trim: (batch: string[]) => void) { let rows: string[] = []; const batch = ['a', 'b']; trim(batch); for (const row of input) rows = [...rows, ...batch]; return rows; }",
    },
    {
      name: "skips arrays reset each iteration",
      code: "function collect(input: string[]) { let rows: string[] = []; for (const row of input) { rows = []; const batch = [row, row.trim()]; rows = [...rows, ...batch]; } return rows; }",
    },
    {
      name: "skips accumulator reads during batch creation",
      code: "function collect(input: string[]) { let rows: string[] = []; for (const row of input) { const batch = [row, String(rows.length)]; rows = [...rows, ...batch]; } return rows; }",
    },
    {
      name: "skips custom loop iterables",
      code: "function collect(input: Iterable<string>) { let rows: string[] = []; for (const row of input) { const batch = [row, row.trim()]; rows = [...rows, ...batch]; } return rows; }",
    },
    {
      name: "skips outputs captured from an outer function",
      code: "function makeCollector() { let rows: string[] = []; return (input: string[]) => { for (const row of input) { const batch = [row, row.trim()]; rows = [...rows, ...batch]; } }; }",
    },
  ],
  invalid: [
    { code: COPY_BATCH_EXAMPLE, output: null, errors: [{ messageId: "copy" }] },
    {
      name: "reports the prefix once when two local batches are spread",
      code: "function collect(input: string[]) { const extras = ['a', 'b'] as const; let rows: string[] = []; for (const row of input) { const batch = [row, row.trim()] as const; rows = [...rows, ...batch, ...extras]; } return rows; }",
      output: null,
      errors: [{ messageId: "copy" }],
    },
  ],
}));

TYPED_TESTER.run("no-growing-array-spread-in-loop audited boundaries", rule, typed({
  valid: [
    {
      name: "preserves fixed literal loop costs",
      code: "function collect() { let rows: string[] = []; for (const row of ['a', 'b', 'c']) { rows = [...rows, row]; } return rows; }",
    },
  ],
  invalid: [],
}));

TYPED_TESTER.run("no-growing-array-spread-in-loop bounded sources", rule, typed({
  valid: [
    "function collect() { const input = ['a', 'b']; let rows: string[] = []; for (const row of input) { rows = [...rows, row]; } return rows; }",
    "function collect() { const fixed = ['a', 'b']; const input = fixed; let rows: string[] = []; for (const row of input) { rows = [...rows, row]; } return rows; }",
    "function collect(input: string[]) { let rows: string[] = []; for (const row of input.slice(0, 3)) { rows = [...rows, row]; } return rows; }",
    "function collect() { let rows: string[] = []; for (const row of Array.of('a', 'b')) { rows = [...rows, row]; } return rows; }",
    "function collect() { const data = { input: ['a', 'b'] }; let rows: string[] = []; for (const row of data.input) { rows = [...rows, row]; } return rows; }",
  ],
  invalid: [
    {
      name: "retains parameter alias coverage",
      code: "function collect(input: string[]) { const source = input; let rows: string[] = []; for (const row of source) { rows = [...rows, row]; } return rows; }",
      output: null,
      errors: [{ messageId: "copy" }],
    },
  ],
}));

const BUCKET = (body: string, setup = "const groups = new Map<string, string[]>();", after = "return groups;") =>
  `function collect(input: string[]) { ${setup} ${body} ${after} }`;
const ADD =
  "const groups = new Map<string, string[]>(); const add = (row: string) => { groups.set(row, [...(groups.get(row) ?? []), row]); };";
const NESTED = (copy: string, after: string) =>
  `function collect(input: string[][]) { const groups = new Map<string, string[]>(); const snapshots: unknown[] = []; for (const rows of input) { for (const row of rows) { ${copy} } ${after} } return snapshots; }`;
const COPY_BUCKET = "for (const row of input) { groups.set(row, [...(groups.get(row) ?? []), row]); }";

TYPED_TESTER.run("no-growing-array-spread-in-loop map buckets", rule, typed({
  valid: [
    { name: "appends to the bucket in place", code: BUCKET("for (const row of input) { const bucket = groups.get(row); if (bucket) bucket.push(row); else groups.set(row, [row]); }") },
    { name: "skips parameter maps", code: `function collect(input: string[], groups: Map<string, string[]>) { ${COPY_BUCKET} }` },
    { name: "skips imported maps", code: `import { groups } from "./groups"; export function collect(input: string[]) { ${COPY_BUCKET} }` },
    { name: "skips exported maps", code: `export const groups = new Map<string, string[]>(); declare const input: string[]; ${COPY_BUCKET}` },
    { name: "skips module maps", code: `const groups = new Map<string, string[]>(); export function collect(input: string[]) { ${COPY_BUCKET} return groups; }` },
    { name: "skips seeded maps", code: BUCKET(COPY_BUCKET, "const groups = new Map<string, string[]>([['a', ['a']]]);") },
    { name: "skips maps observed before the loop", code: BUCKET(COPY_BUCKET, "const groups = new Map<string, string[]>(); observe(groups);") },
    { name: "skips maps read inside the loop", code: BUCKET("for (const row of input) { observe(groups); groups.set(row, [...(groups.get(row) ?? []), row]); }") },
    { name: "skips aliased buckets", code: BUCKET("for (const row of input) { const snapshot = groups.get(row); groups.set(row, [...(groups.get(row) ?? []), row]); keep(snapshot); }") },
    { name: "skips files that call eval", code: BUCKET(COPY_BUCKET, undefined, "eval('groups'); return groups;") },
    { name: "skips reads from hoisted functions", code: BUCKET("for (const row of input) { groups.set(row, [...(groups.get(row) ?? []), row]); read(); } function read() { return groups.size; }") },
    {
      name: "skips closures that an outer loop may run again",
      code: "function collect(input: string[][], later: (() => number)[]) { const groups = new Map<string, string[]>(); for (const rows of input) { for (const row of rows) { groups.set(row, [...(groups.get(row) ?? []), row]); } later.push(() => groups.size); } }",
    },
    { name: "skips different keys", code: BUCKET("for (const row of input) { groups.set(row, [...(groups.get(row.trim()) ?? []), row]); }") },
    { name: "skips keys with calls", code: BUCKET("for (const row of input) { groups.set(row.trim(), [...(groups.get(row.trim()) ?? []), row]); }") },
    { name: "skips computed keys", code: "function collect(input: string[][]) { const groups = new Map<string, string[][]>(); for (const row of input) { groups.set(row[0], [...(groups.get(row[0]) ?? []), row]); } return groups; }" },
    { name: "skips optional lookups", code: BUCKET("for (const row of input) { groups.set(row, [...(groups.get(row)?.slice() ?? []), row]); }") },
    { name: "skips optional stores", code: BUCKET("for (const row of input) { groups?.set(row, [...(groups.get(row) ?? []), row]); }") },
    { name: "skips extra spreads", code: BUCKET("for (const row of input) { groups.set(row, [...(groups.get(row) ?? []), ...input]); }") },
    { name: "skips nonempty defaults", code: BUCKET("for (const row of input) { groups.set(row, [...(groups.get(row) ?? ['first']), row]); }") },
    { name: "skips literal loop inputs", code: BUCKET("for (const row of ['a', 'b']) { groups.set(row, [...(groups.get(row) ?? []), row]); }") },
    { name: "skips shadowed Map", code: `class Map<K, V> { get(key: K): V | undefined { return undefined; } set(key: K, value: V): void {} } ${BUCKET(COPY_BUCKET, "const groups = new Map<string, string[]>();", "")}` },
    { name: "skips weak maps", code: "function collect(input: object[]) { const groups = new WeakMap<object, object[]>(); for (const row of input) { groups.set(row, [...(groups.get(row) ?? []), row]); } return groups; }" },
    { name: "skips custom collections", code: "class Buckets { get(key: string): string[] | undefined { return undefined; } set(key: string, value: string[]): void {} } function collect(input: string[]) { const groups = new Buckets(); for (const row of input) { groups.set(row, [...(groups.get(row) ?? []), row]); } return groups; }" },
    { name: "skips snapshots taken between outer loop passes", code: NESTED("groups.set(row, [...(groups.get(row) ?? []), row]);", "snapshots.push(groups.get('a'));") },
    { name: "skips helpers passed as callbacks", code: BUCKET("input.forEach(add);", ADD) },
    { name: "skips helpers called from another closure", code: BUCKET("const run = () => { for (const row of input) add(row); }; run();", ADD) },
    { name: "skips helpers called once without a loop", code: BUCKET("add('a');", ADD) },
    { name: "skips helpers called for literal inputs", code: BUCKET("for (const row of ['a', 'b']) add(row);", ADD) },
    { name: "skips async helpers", code: BUCKET("for (const row of input) add(row);", ADD.replace("(row: string)", "async (row: string)")) },
    { name: "skips helpers called from class fields", code: BUCKET("for (const row of input) add(row); class Later { x = add('a'); } const before = groups.get('a'); new Later();", ADD, "return before;") },
    { name: "skips named function expressions", code: BUCKET("for (const row of input) add(row);", ADD.replace("(row: string) =>", "function self(row: string)")) },
    { name: "skips Maps read between helper calls", code: BUCKET("for (const row of input) add(row); const before = groups.get('a'); add('a');", ADD, "return before;") },
    { name: "skips Maps read in the loop that calls the helper", code: BUCKET("for (const row of input) { add(row); observe(groups.get(row)); }", ADD) },
    { name: "skips Maps owned by the loop that calls the helper", code: `function collect(input: string[]) { for (const row of input) { ${ADD} add(row); observe(groups); } }` },
    { name: "skips shadowed Set", code: `class Set { constructor(values: string[]) {} } ${BUCKET("for (const row of input) { groups.set(row, new Set([...(groups.get(row) ?? []), row])); }")}` },
  ],
  invalid: [
    { name: "reports an identifier key", code: BUCKET(COPY_BUCKET), output: null, errors: [{ messageId: "bucket" }] },
    {
      name: "reports a member key",
      code: "function collect(input: { kind: string }[]) { const groups = new Map<string, { kind: string }[]>(); for (const row of input) { groups.set(row.kind, [...(groups.get(row.kind) ?? []), row]); } return [...groups]; }",
      output: null,
      errors: [{ messageId: "bucket" }],
    },
    {
      name: "keeps composite string keys",
      code: "function collect(input: { a?: string; b?: string }[]) { const groups = new Map<string, { a?: string }[]>(); for (const row of input) { const key = `${row.a ?? '?'}\\u0000${row.b ?? '?'}`; groups.set(key, [...(groups.get(key) ?? []), row]); } return groups; }",
      output: null,
      errors: [{ messageId: "bucket" }],
    },
    {
      name: "reports derived values from destructured loops",
      code: "function collect(input: { label: string; reason: string }[]) { const groups = new Map<string, string[]>(); for (const { label, reason } of input) { groups.set(label, [...(groups.get(label) || []), reason.trim()]); } return groups; }",
      output: null,
      errors: [{ messageId: "bucket" }],
    },
    { name: "reports reads from later closures", code: BUCKET(COPY_BUCKET, undefined, "return input.map((row) => groups.get(row)?.length);"), output: null, errors: [{ messageId: "bucket" }] },
    { name: "reports while loops", code: BUCKET("let i = 0; while (i < input.length) { const row = input[i++]; groups.set(row, [...(groups.get(row) ?? []), row]); }"), output: null, errors: [{ messageId: "bucket" }] },
    { name: "reports classic for loops", code: BUCKET("for (let i = 0; i < input.length; i++) { const row = input[i]; groups.set(row, [...(groups.get(row) ?? []), row]); }"), output: null, errors: [{ messageId: "bucket" }] },
    { name: "reports nested loops read after the outer loop", code: NESTED("groups.set(row, [...(groups.get(row) ?? []), row]);", "").replace("return snapshots", "return groups"), output: null, errors: [{ messageId: "bucket" }] },
    { name: "reports helpers called in a loop", code: BUCKET("for (const row of input) add(row); add('a');", ADD), output: null, errors: [{ messageId: "bucket" }] },
    {
      name: "reports loops inside a helper",
      code: "function collect(input: string[], more: string[]) { const groups = new Map<string, string[]>(); const add = (rows: string[]) => { for (const row of rows) { groups.set(row, [...(groups.get(row) ?? []), row]); } }; add(input); add(more); return groups; }",
      output: null,
      errors: [{ messageId: "bucket" }],
    },
    { name: "reports function declaration helpers", code: BUCKET("for (const row of input) add(row); function add(row: string) { groups.set(row, [...(groups.get(row) ?? []), row]); }"), output: null, errors: [{ messageId: "bucket" }] },
    { name: "reports copied Set buckets", code: BUCKET("for (const row of input) { groups.set(row, new Set([...(groups.get(row) ?? []), row])); }", "const groups = new Map<string, Set<string>>();"), output: null, errors: [{ messageId: "bucket" }] },
    { name: "reports after a continue prelude", code: BUCKET("for (const row of input) { if (row === '') continue; const key = row.trim(); groups.set(key, [...(groups.get(key) ?? []), row]); }"), output: null, errors: [{ messageId: "bucket" }] },
  ],
}));
