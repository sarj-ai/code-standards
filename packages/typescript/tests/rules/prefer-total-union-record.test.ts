import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-total-union-record.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, ruleTester, typed } from "./_tester.js";

const TABLE = "const labels: Record<string, string> = { failed: 'red', passed: 'green' };";
const DOMAIN = "type State = 'failed' | 'passed';";
const LOOKUP = "export const label = (state: State) => labels[state];";
const CLOSED_LOOKUP = `${DOMAIN} ${TABLE} ${LOOKUP}`;
const LARGE_DOMAIN = Array.from({ length: 65 }, (_, key) => `'state${key}'`).join(" | ");

ruleTester({ cwd: FIXTURES }).run("prefer-total-union-record", rule, typed({
  valid: [
    { name: "keeps the open receipt reason", code: `${TABLE} export const adjustment = (reason: null | string | undefined) => reason == null ? null : labels[reason];` },
    { name: "keeps forward-compatible flag states from a string schema", code: `import { z } from 'zod'; const analysis = z.object({ flagsState: z.string() }); ${TABLE} export const display = (state: z.infer<typeof analysis>['flagsState'] | null) => state === null ? 'None' : labels[state] ?? 'Unavailable';` },
    { name: "keeps extensible server conflict codes", code: `import { z } from 'zod'; const detail = z.string(); ${TABLE} export const conflict = (input: unknown) => labels[detail.parse(input)] ?? 'Conflict';` },
    { name: "keeps transfer keys extended by a spread", code: `${DOMAIN} const labels: Record<string, string> = { failed: 'red', ...{ passed: 'green' } }; ${LOOKUP}` },
    { name: "abstains on a static-only record owned by the widening rule", code: `${TABLE} export const label = labels['passed'];` },
    { name: "leaves unknown-valued records to the widening rule", code: `${DOMAIN} const labels: Record<string, unknown> = { failed: 'red', passed: 'green' }; ${LOOKUP}` },
    { name: "abstains when even one lookup has an open key", code: `${CLOSED_LOOKUP} export const fallback = (key: string) => labels[key];` },
    { name: "abstains on a whole-table escape", code: `${CLOSED_LOOKUP} export const items = Object.entries(labels);` },
    { name: "abstains on a re-exported table binding", code: `${CLOSED_LOOKUP} export { labels };` },
    { name: "abstains on a member write", code: `${CLOSED_LOOKUP} export function update(state: State) { labels[state] = 'gray'; }` },
    { name: "abstains on a nested optional delete", code: `${DOMAIN} const labels: Record<string, { note?: string }> = { passed: { note: 'green' } }; export const remove = (state: State) => delete labels[state]?.note;` },
    { name: "abstains on receiver calls", code: `${DOMAIN} const labels: Record<string, () => string> = { failed() { return this.passed(); }, passed() { return 'green'; } }; export const label = (state: State) => labels[state]();` },
    { name: "keeps existing total contracts", code: `${DOMAIN} const exact = { failed: 'red', passed: 'green' } satisfies Record<State, string>; export const run = (state: State) => exact[state];` },
    { name: "exempts empty mutable Partial<Record<U, V>> accumulators", code: `${DOMAIN} const counts: Partial<Record<State, number>> = {}; export const add = (state: State) => { counts[state] = 1; };` },
    { name: "exempts mutated Partial<Record<U, V>> tables", code: `${DOMAIN} const labels: Partial<Record<State, string>> = { failed: 'red' }; export const set = (state: State, value: string) => { labels[state] = value; };` },
    { name: "exempts Partial<Record<U, V>> function parameters", code: `${DOMAIN} export const merge = (overrides?: Partial<Record<State, string>>) => overrides?.failed;` },
    { name: "exempts Partial<Record<string, V>> with open string keys", code: "export const labels: Partial<Record<string, string>> = { failed: 'red' };" },
    { name: "exempts Partial<Record<U, V>> with spread initializer", code: `${DOMAIN} declare const base: Partial<Record<State, string>>; export const labels: Partial<Record<State, string>> = { ...base, failed: 'red' };` },
    { name: "keeps a satisfies Partial<Record<U, V>> table whose own type lists its keys", code: `${DOMAIN} export const labels = { failed: 'red' } as const satisfies Partial<Record<State, string>>;` },
    { name: "keeps a string-indexed table that satisfies a total record", code: `${DOMAIN} const labels: Record<string, string | null> = { failed: 'red', passed: null } satisfies Record<State, string | null>; export const label = (key: string) => labels[key];` },
    { name: "keeps a string-indexed satisfies Partial<Record<U, V>> table that is written", code: `${DOMAIN} const labels: Record<string, string> = { failed: 'red' } satisfies Partial<Record<State, string>>; export const set = (key: string) => { labels[key] = 'blue'; };` },
    { name: "abstains when satisfies checks an asserted type instead of the object", code: `${DOMAIN} const labels: Record<string, string> = { failed: 'red', passed: 'green' } as { failed: string } satisfies Partial<Record<State, string>>; export const label = (key: string) => labels[key];` },
    { name: "abstains on a shadowed Record type", code: `${CLOSED_LOOKUP} type Record<K, V> = { [key: string]: V };` },
    { name: "abstains on a shadowed Readonly wrapper around Record<string, V>", code: `type Readonly<T> = { [K in keyof T]: T[K] }; ${DOMAIN} const labels: Readonly<Record<string, string>> = { failed: 'red', passed: 'green' }; ${LOOKUP}` },
    { name: "abstains on an unresolved domain", code: `${TABLE} type State = Missing; ${LOOKUP}` },
    { name: "abstains beyond the key bound", code: `type State = ${LARGE_DOMAIN}; ${TABLE} ${LOOKUP}` },
    { name: "abstains in a non-module script", code: `${DOMAIN} ${TABLE} function label(state: State) { return labels[state]; }` },
    { name: "abstains with no compiler services", code: CLOSED_LOOKUP, settings: { sarj: { typeAware: false } } },
  ],
  invalid: [
    { name: "leaves code alone that the edit would stop from compiling: reactState", code: "type Kind = \"a\" | \"b\"; const T: Record<string, number> = { a: 1, b: 2 }; declare const React: { useState<S>(s: S): [S, (s: S) => void] }; export function f(k: Kind) { const [v, setV] = React.useState(T[k]); setV(undefined); return v; }", output: null, errors: [{ messageId: "total", suggestions: [] }] },
    { name: "leaves code alone that the edit would stop from compiling: letLookup", code: "type Kind = \"a\" | \"b\"; const T: Record<string, number> = { a: 1, b: 2 }; export function f(k: Kind, c: boolean) { let v = T[k]; if (c) v = undefined; return v; }", output: null, errors: [{ messageId: "total", suggestions: [] }] },
    { name: "leaves code alone that the edit would stop from compiling: partialLet", code: "type Kind = \"a\" | \"b\"; const T: Partial<Record<Kind, number>> = { a: 1, b: 2 }; export function f(k: Kind, c: boolean) { let v = T[k]; if (c) v = undefined; return v; }", output: null, errors: [{ messageId: "partial", suggestions: [] }] },
    { name: "leaves code alone that the edit would stop from compiling: partialArr", code: "type Kind = \"a\" | \"b\"; const T: Partial<Record<Kind, number>> = { a: 1, b: 2 }; export function f(k: Kind) { const o = [T[k]]; o.push(undefined); return o; }", output: null, errors: [{ messageId: "partial", suggestions: [] }] },
    { name: "leaves code alone that the edit would stop from compiling: partialRet", code: "type Kind = \"a\" | \"b\"; const T: Partial<Record<Kind, number>> = { a: 1, b: 2 }; function g() { return T; } export function f() { const o = g(); delete o.b; return o; }", output: null, errors: [{ messageId: "partial", suggestions: [] }] },
    { name: "leaves code alone that the edit would stop from compiling: partialSpread", code: "type Kind = \"a\" | \"b\"; const T: Partial<Record<Kind, number>> = { a: 1, b: 2 }; export function f() { const o = { ...T }; o.a = undefined; delete o.b; return o; }", output: null, errors: [{ messageId: "partial", suggestions: [] }] },
    {
      name: "never applies the edit by itself, because inferred types can depend on the lookup",
      code: `${DOMAIN}\nconst labels: Partial<Record<State, string>> = { failed: 'red', passed: 'green' };\nexport const run = (state: State) => { const label = labels[state]; let shown = label; shown = undefined; return shown; };`,
      output: null,
      errors: [{ messageId: "partial", suggestions: [{ messageId: "partial", output: `${DOMAIN}\nconst labels: Record<State, string> = { failed: 'red', passed: 'green' };\nexport const run = (state: State) => { const label = labels[state]; let shown = label; shown = undefined; return shown; };` }] }],
    },
    {
      name: "reports on the declaration line so eslint-disable-next-line suppresses the diagnostic under oxlint",
      code: [
        DOMAIN,
        "// eslint-disable-next-line @sarj/prefer-total-union-record -- intentional",
        TABLE,
        LOOKUP,
      ].join("\n"),
      output: null,
      errors: [{ messageId: "total", line: 3, data: { domain: "State", missing: "" }, suggestions: [{ messageId: "total", output: [
          DOMAIN,
          "// eslint-disable-next-line @sarj/prefer-total-union-record -- intentional",
          "const labels: Record<State, string> = { failed: 'red', passed: 'green' };",
          LOOKUP,
        ].join("\n") }] }],
    },
    {
      name: "retains exhaustiveness for a complete call-state table",
      code: `type CallState = 'failed' | 'no verdict' | 'passed' | 'running';\nconst dot: Record<string, string> = { failed: 'red', 'no verdict': 'gray', passed: 'green', running: 'gray' };\nexport const color = (call: { state: CallState }) => dot[call.state];`,
      output: null,
      errors: [{ messageId: "total", line: 2, column: 10, data: { domain: "CallState", missing: "" }, suggestions: [{ messageId: "total", output: `type CallState = 'failed' | 'no verdict' | 'passed' | 'running';\nconst dot: Record<CallState, string> = { failed: 'red', 'no verdict': 'gray', passed: 'green', running: 'gray' };\nexport const color = (call: { state: CallState }) => dot[call.state];` }] }],
    },
    {
      name: "suggests complete string index signature to Record<Alias, V>",
      code: `${DOMAIN}\nconst labels: { [k: string]: string } = { failed: 'red', passed: 'green' };\n${LOOKUP}`,
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [{ messageId: "total", output: `${DOMAIN}\nconst labels: Record<State, string> = { failed: 'red', passed: 'green' };\n${LOOKUP}` }] }],
    },
    {
      name: "suggests complete readonly string index signature to Readonly<Record<Alias, V>>",
      code: `${DOMAIN}\nconst labels: { readonly [k: string]: string } = { failed: 'red', passed: 'green' };\n${LOOKUP}`,
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [{ messageId: "total", output: `${DOMAIN}\nconst labels: Readonly<Record<State, string>> = { failed: 'red', passed: 'green' };\n${LOOKUP}` }] }],
    },
    {
      name: "suggests complete Readonly<Record<string, V>> to Readonly<Record<Alias, V>>",
      code: `${DOMAIN}\nconst labels: Readonly<Record<string, string>> = { failed: 'red', passed: 'green' };\n${LOOKUP}`,
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [{ messageId: "total", output: `${DOMAIN}\nconst labels: Readonly<Record<State, string>> = { failed: 'red', passed: 'green' };\n${LOOKUP}` }] }],
    },
    {
      name: "suggests complete Readonly<{ [k: string]: V }> to Readonly<Record<Alias, V>>",
      code: `${DOMAIN}\nconst labels: Readonly<{ [k: string]: string }> = { failed: 'red', passed: 'green' };\n${LOOKUP}`,
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [{ messageId: "total", output: `${DOMAIN}\nconst labels: Readonly<Record<State, string>> = { failed: 'red', passed: 'green' };\n${LOOKUP}` }] }],
    },
    {
      name: "suggests complete Readonly<{ readonly [k: string]: V }> without doubling Readonly",
      code: `${DOMAIN}\nconst labels: Readonly<{ readonly [k: string]: string }> = { failed: 'red', passed: 'green' };\n${LOOKUP}`,
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [{ messageId: "total", output: `${DOMAIN}\nconst labels: Readonly<Record<State, string>> = { failed: 'red', passed: 'green' };\n${LOOKUP}` }] }],
    },
    {
      name: "flags exported Readonly<Record<string, V>> without fixing",
      code: `${DOMAIN}\nexport const labels: Readonly<Record<string, string>> = { failed: 'red', passed: 'green' };\n${LOOKUP}`,
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "suggests complete non-exported Partial<Record<K, V>>",
      code: `${DOMAIN}\nconst labels: Partial<Record<State, string>> = { failed: 'red', passed: 'green' };\n${LOOKUP}`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [{ messageId: "partial", output: `${DOMAIN}\nconst labels: Record<State, string> = { failed: 'red', passed: 'green' };\n${LOOKUP}` }] }],
    },
    {
      name: "suggests complete non-exported Readonly<Partial<Record<K, V>>>",
      code: `${DOMAIN}\nconst labels: Readonly<Partial<Record<State, string>>> = { failed: 'red', passed: 'green' };\n${LOOKUP}`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [{ messageId: "partial", output: `${DOMAIN}\nconst labels: Readonly<Record<State, string>> = { failed: 'red', passed: 'green' };\n${LOOKUP}` }] }],
    },
    {
      name: "suggests complete non-exported Partial<Readonly<Record<K, V>>>",
      code: `${DOMAIN}\nconst labels: Partial<Readonly<Record<State, string>>> = { failed: 'red', passed: 'green' };\n${LOOKUP}`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [{ messageId: "partial", output: `${DOMAIN}\nconst labels: Readonly<Record<State, string>> = { failed: 'red', passed: 'green' };\n${LOOKUP}` }] }],
    },
    {
      name: "suggests Partial<Record<K, V | undefined>> when V already permits undefined",
      code: `${DOMAIN}\nconst labels: Partial<Record<State, string | undefined>> = { failed: 'red', passed: undefined };\n${LOOKUP}`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [{ messageId: "partial", output: `${DOMAIN}\nconst labels: Record<State, string | undefined> = { failed: 'red', passed: undefined };\n${LOOKUP}` }] }],
    },
    {
      name: "suggests Partial<Record<K, V>> with method shorthand and property shorthand",
      code: [
        DOMAIN,
        "const failed = 'red';",
        "const passed = 'green';",
        "const labels: Partial<Record<State, string>> = { failed, passed };",
        "const handlers: Partial<Record<State, () => string>> = { failed() { return 'red'; }, passed() { return 'green'; } };",
        "export const run = (state: State) => labels[state] ?? handlers[state]?.();",
      ].join("\n"),
      output: null,
      errors: [
        {
          messageId: "partial",
          data: { domain: "State", missing: "" },
          suggestions: [{
            messageId: "partial",
            output: [
              DOMAIN,
              "const failed = 'red';",
              "const passed = 'green';",
              "const labels: Record<State, string> = { failed, passed };",
              "const handlers: Partial<Record<State, () => string>> = { failed() { return 'red'; }, passed() { return 'green'; } };",
              "export const run = (state: State) => labels[state] ?? handlers[state]?.();",
            ].join("\n"),
          }],
        },
        {
          messageId: "partial",
          data: { domain: "State", missing: "" },
          suggestions: [{
            messageId: "partial",
            output: [
              DOMAIN,
              "const failed = 'red';",
              "const passed = 'green';",
              "const labels: Partial<Record<State, string>> = { failed, passed };",
              "const handlers: Record<State, () => string> = { failed() { return 'red'; }, passed() { return 'green'; } };",
              "export const run = (state: State) => labels[state] ?? handlers[state]?.();",
            ].join("\n"),
          }],
        },
      ],
    },
    {
      name: "suggests Partial<Record<inline union, V>> without a named alias",
      code: "const labels: Partial<Record<'failed' | 'passed', string>> = { failed: 'red', passed: 'green' };\nexport const run = (state: 'failed' | 'passed') => labels[state];",
      output: null,
      errors: [{ messageId: "partial", data: { domain: "the finite key union", missing: "" }, suggestions: [{ messageId: "partial", output: "const labels: Record<'failed' | 'passed', string> = { failed: 'red', passed: 'green' };\nexport const run = (state: 'failed' | 'passed') => labels[state];" }] }],
    },
    {
      name: "preserves multiline layout and CRLF line endings in the suggestion",
      code: [
        DOMAIN,
        "const labels: Record<",
        "  string,",
        "  string",
        "> = { failed: 'red', passed: 'green' };",
        "const notes: Readonly<",
        "  Partial<",
        "    Record<State, string>",
        "  >",
        "> = { failed: 'retry', passed: 'ok' };",
        "export const run = (state: State) => labels[state] + (notes[state] ?? '');",
      ].join("\r\n"),
      output: null,
      errors: [
        {
          messageId: "total",
          data: { domain: "State", missing: "" },
          suggestions: [{
            messageId: "total",
            output: [
              DOMAIN,
              "const labels: Record<",
              "  State,",
              "  string",
              "> = { failed: 'red', passed: 'green' };",
              "const notes: Readonly<",
              "  Partial<",
              "    Record<State, string>",
              "  >",
              "> = { failed: 'retry', passed: 'ok' };",
              "export const run = (state: State) => labels[state] + (notes[state] ?? '');",
            ].join("\r\n"),
          }],
        },
        {
          messageId: "partial",
          data: { domain: "State", missing: "" },
          suggestions: [{
            messageId: "partial",
            output: [
              DOMAIN,
              "const labels: Record<",
              "  string,",
              "  string",
              "> = { failed: 'red', passed: 'green' };",
              "const notes: Readonly<",
              "  Record<State, string>",
              "> = { failed: 'retry', passed: 'ok' };",
              "export const run = (state: State) => labels[state] + (notes[state] ?? '');",
            ].join("\r\n"),
          }],
        },
      ],
    },
    {
      name: "preserves Unicode line separators inside string literals",
      code: `${DOMAIN}\nconst labels: Record<string, string> = { failed: 'line1\u2028line2', passed: 'para1\u2029para2' };\n${LOOKUP}`,
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [{ messageId: "total", output: `${DOMAIN}\nconst labels: Record<State, string> = { failed: 'line1\u2028line2', passed: 'para1\u2029para2' };\n${LOOKUP}` }] }],
    },
    {
      name: "suggests edits for local tables but not for exported ones in the same file",
      code: [
        DOMAIN,
        "const labels: Record<string, string> = { failed: 'red', passed: 'green' };",
        "export const exportedPartial: Partial<Record<State, string>> = { failed: 'red', passed: 'green' };",
        "const localPartial: Partial<Record<State, string>> = { failed: 'red', passed: 'green' };",
        "export const run = (state: State) => labels[state] + (localPartial[state] ?? '');",
      ].join("\n"),
      output: null,
      errors: [
        {
          messageId: "total",
          data: { domain: "State", missing: "" },
          suggestions: [{
            messageId: "total",
            output: [
              DOMAIN,
              "const labels: Record<State, string> = { failed: 'red', passed: 'green' };",
              "export const exportedPartial: Partial<Record<State, string>> = { failed: 'red', passed: 'green' };",
              "const localPartial: Partial<Record<State, string>> = { failed: 'red', passed: 'green' };",
              "export const run = (state: State) => labels[state] + (localPartial[state] ?? '');",
            ].join("\n"),
          }],
        },
        { messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] },
        {
          messageId: "partial",
          data: { domain: "State", missing: "" },
          suggestions: [{
            messageId: "partial",
            output: [
              DOMAIN,
              "const labels: Record<string, string> = { failed: 'red', passed: 'green' };",
              "export const exportedPartial: Partial<Record<State, string>> = { failed: 'red', passed: 'green' };",
              "const localPartial: Record<State, string> = { failed: 'red', passed: 'green' };",
              "export const run = (state: State) => labels[state] + (localPartial[state] ?? '');",
            ].join("\n"),
          }],
        },
      ],
    },
    {
      name: "lists missing keys across computed and static reads",
      code: "const states = ['failed', 'passed', 'running'] as const; type State = typeof states[number]; const labels: { [key: string]: string } = { failed: 'red' }; export const label = (state: State) => labels[state] ?? labels.unknown;",
      output: null,
      errors: [{ messageId: "total", data: { domain: "the finite key union", missing: ' Add entries for "passed", "running", "unknown".' }, suggestions: [] }],
    },
    {
      name: "combines different finite domains on the same table",
      code: `${CLOSED_LOOKUP} export const extra = (state: 'running' | 'queued') => labels[state];`,
      output: null,
      errors: [{ messageId: "total", data: { domain: "the finite key union", missing: ' Add entries for "queued", "running".' }, suggestions: [] }],
    },
    {
      name: "bails out on stringIndex when initializer contains extra keys beyond the union",
      code: `${DOMAIN} const labels: Record<string, string> = { failed: 'red', passed: 'green', extra: 'blue' }; ${LOOKUP}`,
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "catches directly exported string-indexed tables without fixing",
      code: `${DOMAIN} export ${TABLE} ${LOOKUP}`,
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on stringIndex when key union is inline without an alias",
      code: `${TABLE} export const label = (state: 'failed' | 'passed') => labels[state];`,
      output: null,
      errors: [{ messageId: "total", data: { domain: "the finite key union", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on stringIndex when key alias is block-scoped and not in scope at annotation",
      code: [
        TABLE,
        "export function make() {",
        "  type State = 'failed' | 'passed';",
        "  return (state: State) => labels[state];",
        "}",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on stringIndex when module-level type alias is shadowed by a different inner alias",
      code: [
        "type State = 'other' | 'another';",
        TABLE,
        "export function make() {",
        "  type State = 'failed' | 'passed';",
        "  return (state: State) => labels[state];",
        "}",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on stringIndex when key alias is generic",
      code: [
        "type WithFallback<K extends string> = K | 'passed';",
        TABLE,
        "export const label = (state: WithFallback<'failed'>) => labels[state];",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "total", data: { domain: "WithFallback", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on string index signature when Record is shadowed",
      code: [
        "type Record<K, V> = { [key: string]: V };",
        DOMAIN,
        "const labels: { [key: string]: string } = { failed: 'red', passed: 'green' };",
        LOOKUP,
      ].join("\n"),
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on readonly string index signature when Readonly is shadowed",
      code: [
        "type Readonly<T> = { custom: T };",
        DOMAIN,
        "const labels: { readonly [key: string]: string } = { failed: 'red', passed: 'green' };",
        LOOKUP,
      ].join("\n"),
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on string index signature with a custom key type alias",
      code: [
        "type Key = string;",
        DOMAIN,
        "const labels: { [key: Key]: string } = { failed: 'red', passed: 'green' };",
        LOOKUP,
      ].join("\n"),
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on stringIndex when comments exist inside the type annotation",
      code: `${DOMAIN} const labels: Record</* key */ string, string> = { failed: 'red', passed: 'green' }; ${LOOKUP}`,
      output: null,
      errors: [{ messageId: "total", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "flags module-level Partial<Record<Union, V>> lookup tables with missing keys without fixing",
      code: `${DOMAIN} const labels: Partial<Record<State, string>> = { failed: 'red' }; export const run = (state: State) => labels[state];`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: ' Add explicit entries (such as `undefined` or `null`) for "passed".' }, suggestions: [] }],
    },
    {
      name: "flags exported Partial<Record<Union, V>> lookup tables even without local reads",
      code: `${DOMAIN} export const labels: Partial<Record<State, string>> = { failed: 'red' };`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: ' Add explicit entries (such as `undefined` or `null`) for "passed".' }, suggestions: [] }],
    },
    {
      name: "flags Readonly<Partial<Record<Union, V>>> lookup tables without fixing when exported",
      code: `${DOMAIN} export const labels: Readonly<Partial<Record<State, string>>> = { failed: 'red', passed: 'green' };`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "flags a missing key hidden by a string index over satisfies Partial<Record<Union, V>>",
      code: `${DOMAIN} export const labels: Readonly<Record<string, string>> = { failed: 'red' } as const satisfies Partial<Record<State, string>>;`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: ' Add explicit entries (such as `undefined` or `null`) for "passed".' }, suggestions: [] }],
    },
    {
      name: "suggests a complete string-indexed satisfies Partial<Record<Union, V>>",
      code: `${DOMAIN} const labels: Record<string, string> = { failed: 'red', passed: 'green' } satisfies Partial<Record<State, string>>; export const label = (key: string) => labels[key];`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [{ messageId: "partial", output: `${DOMAIN} const labels: Record<string, string> = { failed: 'red', passed: 'green' } satisfies Record<State, string>; export const label = (key: string) => labels[key];` }] }],
    },
    {
      name: "bails out on re-exported Partial<Record<Union, V>>",
      code: `${DOMAIN} const labels: Partial<Record<State, string>> = { failed: 'red', passed: 'green' }; export { labels };`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on default-exported Partial<Record<Union, V>>",
      code: `${DOMAIN} const labels: Partial<Record<State, string>> = { failed: 'red', passed: 'green' }; export default labels;`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on Partial<Record<Union, V>> when an initializer property is undefined",
      code: `${DOMAIN} const labels: Partial<Record<State, string>> = { failed: 'red', passed: undefined }; ${LOOKUP}`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on Partial<Record<Union, V>> when an initializer value type permits undefined",
      code: `${DOMAIN} declare const maybe: string | undefined; const labels: Partial<Record<State, string>> = { failed: 'red', passed: maybe }; ${LOOKUP}`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on Partial<Record<Union, V>> when typeof TABLE is referenced",
      code: `${DOMAIN} const labels: Partial<Record<State, string>> = { failed: 'red', passed: 'green' }; export type Labels = typeof labels;`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on Partial<Record<Union, V>> when typeof TABLE member is referenced",
      code: `${DOMAIN} const labels: Partial<Record<State, string>> = { failed: 'red', passed: 'green' }; export type FailedLabel = typeof labels.failed;`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on Partial<Record<Union, V>> when a local alias mutates or deletes a key",
      code: `${DOMAIN} const labels: Partial<Record<State, string>> = { failed: 'red', passed: 'green' }; const alias = labels; export function drop() { delete alias.failed; }`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on Partial<Record<Union, V>> when a local alias is reassigned",
      code: `${DOMAIN} const labels: Partial<Record<State, string>> = { failed: 'red', passed: 'green' }; let current = labels; export function reset() { current = { failed: 'orange' }; return current; }`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on Partial<Record<Union, V>> when an unannotated local alias is exported",
      code: `${DOMAIN} const labels: Partial<Record<State, string>> = { failed: 'red', passed: 'green' }; export const alias = labels;`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on Readonly<Partial<Record<Union, V>>> when Readonly is shadowed",
      code: `type Readonly<T> = { [K in keyof T]?: T[K] }; ${DOMAIN} const labels: Readonly<Partial<Record<State, string>>> = { failed: 'red', passed: 'green' }; ${LOOKUP}`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
    {
      name: "bails out on Partial<Record<Union, V>> when comments exist inside the type annotation",
      code: `${DOMAIN} const labels: Partial</* keep */ Record<State, string>> = { failed: 'red', passed: 'green' }; ${LOOKUP}`,
      output: null,
      errors: [{ messageId: "partial", data: { domain: "State", missing: "" }, suggestions: [] }],
    },
  ],
}));

it("offers its edit as a suggestion and executes the documented examples", async () => {
  expect(RULES["prefer-total-union-record"].documentation.autofix).toBe("suggestion");
  await expect(verifyRuleExamples(RULES["prefer-total-union-record"])).resolves.toBeGreaterThan(0);
});
