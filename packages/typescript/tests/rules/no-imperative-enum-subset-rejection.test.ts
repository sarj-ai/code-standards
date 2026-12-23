import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-imperative-enum-subset-rejection.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, ruleTester, typed } from "./_tester.js";

const TESTER = ruleTester({ cwd: FIXTURES });

TESTER.run("no-imperative-enum-subset-rejection", rule, typed({
  valid: [
    {
      name: "accepts narrowed Exclude parameter with no runtime throw guard",
      code: "type Mode = 'create' | 'update' | 'restore'; export function apply(mode: Exclude<Mode, 'restore'>) { return mode; }",
    },
    {
      name: "exempts open string boundary validation",
      code: "export function parseMode(raw: string) { if (raw === 'restore') { throw new Error('bad'); } return raw; }",
    },
    {
      name: "exempts freshly-fetched local variable guard",
      code: "type Mode = 'create' | 'restore'; declare function fetchMode(): Mode; export function run() { const mode = fetchMode(); if (mode === 'restore') { throw new Error('unsupported'); } return mode; }",
    },
    {
      name: "exempts standalone assertion helper without subsequent handler logic",
      code: "type Mode = 'create' | 'restore'; export function ensureWritable(mode: Mode): void { if (mode === 'restore') { throw new Error('readonly'); } }",
    },
    {
      name: "exempts type-predicate assertion functions",
      code: "type Mode = 'create' | 'restore'; export function assertWritable(mode: Mode): asserts mode is 'create' { if (mode === 'restore') { throw new Error('readonly'); } console.log(mode); }",
    },
    {
      name: "exempts guards that return rather than throw",
      code: "type Mode = 'create' | 'restore'; export function run(mode: Mode) { if (mode === 'restore') { return null; } return mode; }",
    },
    {
      name: "exempts single-member optional parameter nullish guard",
      code: "export function run(mode?: 'apply') { if (mode !== 'apply') { throw new Error('required'); } return mode; }",
    },
    {
      name: "exempts branch blocks that handle the variant conditionally before throwing",
      code: "type Phase = 'created' | 'pending' | 'done'; export function advance(phase: Phase, ok: boolean) { if (phase === 'created') { if (ok) return 'ok'; throw new Error('bad'); } return phase; }",
    },
    {
      name: "exempts callback parameters typed by the callee",
      code: "type Item = { kind: 'ok'; data: string } | { kind: 'error'; error: string }; declare const items: readonly Item[]; export const data = items.map((item) => { if (item.kind === 'error') throw new Error(item.error); return item.data; });",
    },
    {
      name: "exempts destructured callback parameters typed by the callee",
      code: "type Mode = 'create' | 'restore'; declare function each(work: (input: { mode: Mode }) => string): void; each(({ mode }) => { if (mode === 'restore') throw new Error('bad'); return mode; });",
    },
    {
      name: "exempts test files",
      code: "type Mode = 'create' | 'restore'; export function run(mode: Mode) { if (mode === 'restore') { throw new Error('bad'); } return mode; }",
      filename: "sync.test.ts",
    },
    {
      name: "abstains when type-aware services are disabled",
      code: "type Mode = 'create' | 'restore'; export function run(mode: Mode) { if (mode === 'restore') { throw new Error('bad'); } return mode; }",
      settings: { sarj: { typeAware: false } },
    },
  ],
  invalid: [
    {
      name: "flags direct finite-union parameter equality throw guard",
      code: "type Mode = 'create' | 'update' | 'restore'; export function run(mode: Mode) { if (mode === 'restore') { throw new Error('unsupported'); } return mode; }",
      errors: [{ messageId: "rejectByEquality" }],
    },
    {
      name: "flags discriminated-union property inequality throw guard",
      code: "type Source = { sourceKind: 'flag'; id: string } | { sourceKind: 'manual'; note: string }; export function inspect(source: Source) { if (source.sourceKind !== 'flag') throw new Error('flag only'); return source.id; }",
      errors: [{ messageId: "rejectByInequality" }],
    },
    {
      name: "flags destructured object parameter guard",
      code: "type Mode = 'create' | 'update' | 'restore'; export function run({ mode }: { mode: Mode }) { if (mode === 'restore') throw new Error('bad'); return mode; }",
      errors: [{ messageId: "rejectByEquality" }],
    },
    {
      name: "flags disjunction rejecting multiple union variants",
      code: "type Mode = 'create' | 'update' | 'restore' | 'archive'; export function run(mode: Mode) { if (mode === 'restore' || mode === 'archive') { throw new Error('unsupported'); } return mode; }",
      errors: [{ messageId: "rejectByEquality" }],
    },
    {
      name: "flags array includes guard rejecting a subset of variants",
      code: "type Mode = 'create' | 'update' | 'restore'; export function run(mode: Mode) { if (!['create', 'update'].includes(mode)) { throw new Error('unsupported'); } return mode; }",
      errors: [{ messageId: "rejectByInequality" }],
    },
    {
      name: "flags annotated arrow function parameters",
      code: "type Mode = 'create' | 'restore'; export const run = (mode: Mode) => { if (mode === 'restore') throw new Error('bad'); return mode; };",
      errors: [{ messageId: "rejectByEquality" }],
    },
    {
      name: "flags method parameter guard in a class",
      code: "type Mode = 'create' | 'restore'; export class Runner { run(mode: Mode) { if (mode === 'restore') { throw new Error('unsupported'); } return mode; } }",
      errors: [{ messageId: "rejectByEquality" }],
    },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-imperative-enum-subset-rejection"])).resolves.toBeGreaterThan(0);
});
