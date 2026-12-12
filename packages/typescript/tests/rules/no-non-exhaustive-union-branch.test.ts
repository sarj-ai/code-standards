import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-non-exhaustive-union-branch.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, ruleTester, typed } from "./_tester.js";

const TESTER = ruleTester({ cwd: FIXTURES });

TESTER.run("no-non-exhaustive-union-branch", rule, typed({
  valid: [
    {
      name: "exempts single-branch boolean predicate",
      code: "type Status = 'idle' | 'running' | 'done'; export const poll = (status: Status) => status === 'running' ? 1500 : false;",
    },
    {
      name: "exempts single-branch presence predicate",
      code: "type Status = 'active' | 'paused' | 'archived'; export const badge = (status: Status) => status === 'active' ? 'ON' : null;",
    },
    {
      name: "exempts two-member union ternary",
      code: "type Direction = 'asc' | 'desc'; export const label = (dir: Direction) => dir === 'asc' ? 'Up' : 'Down';",
    },
    {
      name: "exempts two-member union if/else",
      code: "type Direction = 'asc' | 'desc'; export function label(dir: Direction) { if (dir === 'asc') { return 'Up'; } else { return 'Down'; } }",
    },
    {
      name: "exempts two-member nullable union chained ternary when only null remains",
      code: "type Direction = 'asc' | 'desc' | null; export const label = (dir: Direction) => dir === 'asc' ? 'Up' : dir === 'desc' ? 'Down' : 'None';",
    },
    {
      name: "exempts open string chained ternary",
      code: "export const label = (lang: string) => lang === 'ar' ? 'Arabic' : lang === 'ur' ? 'Urdu' : 'English';",
    },
    {
      name: "exempts open string union containing string & {}",
      code: "type Lang = 'ar' | 'ur' | 'en' | (string & {}); export const label = (lang: Lang) => lang === 'ar' ? 'Arabic' : lang === 'ur' ? 'Urdu' : 'Other';",
    },
    {
      name: "exempts if/else-if chain without a catch-all else",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { if (outcome === 'invited') { return 1; } else if (outcome === 'converged') { return 2; } return 3; }",
    },
    {
      name: "exempts if/else-if chain whose else throws",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { if (outcome === 'invited') { return 1; } else if (outcome === 'converged') { return 2; } else { throw new Error('unexpected'); } }",
    },
    {
      name: "exempts if/else-if chain that explicitly covers every union member",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function track(outcome: Outcome) { if (outcome === 'invited') { return 1; } else if (outcome === 'converged') { return 2; } else if (outcome === 'failed') { return 3; } else { return 0; } }",
    },
    {
      name: "exempts chain comparing different subjects",
      code: "type State = 'a' | 'b' | 'c'; export const pick = (x: State, y: State) => x === 'a' ? 1 : y === 'b' ? 2 : 3;",
    },
    {
      name: "exempts sparse nullish-fallback projections leaving two or more variants unhandled",
      code: "type Mode = 'none' | 'preserve' | 'classic' | 'automatic' | 'automatic-dev'; export const runtime = (m: Mode) => m === 'automatic' ? 'jsx-runtime' : m === 'automatic-dev' ? 'jsx-dev-runtime' : undefined;",
    },
    {
      name: "exempts very large finite unions above the 16-member bound",
      code: `type Big = ${Array.from({ length: 17 }, (_, i) => `'k${i}'`).join(" | ")}; export const label = (k: Big) => k === 'k0' ? 'zero' : k === 'k1' ? 'one' : 'other';`,
    },
    {
      name: "abstains when type-aware services are disabled",
      code: "type Locale = 'ar' | 'en' | 'ur'; export const name = (l: Locale) => l === 'ar' ? 'Arabic' : l === 'ur' ? 'Urdu' : 'English';",
      settings: { sarj: { typeAware: false } },
    },
  ],
  invalid: [
    {
      name: "flags chained ternary absorbing an unnamed union variant",
      code: "type Locale = 'ar' | 'en' | 'ur'; export const name = (locale: Locale) => locale === 'ar' ? 'Arabic' : locale === 'ur' ? 'Urdu' : 'English';",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags chained if/else-if/else absorbing an unnamed union variant",
      code: "type Outcome = 'invited' | 'converged' | 'failed'; export function count(outcome: Outcome) { let failed = 0; if (outcome === 'invited') { return 1; } else if (outcome === 'converged') { return 2; } else { failed += 1; } return failed; }",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags discriminated union property access in chained ternary",
      code: "type Event = { kind: 'created' } | { kind: 'updated' } | { kind: 'deleted' }; export const badge = (ev: Event) => ev.kind === 'created' ? 'New' : ev.kind === 'updated' ? 'Edited' : 'Removed';",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags chained ternary with multiple missing variants",
      code: "type Status = 'draft' | 'queued' | 'running' | 'failed' | 'done'; export const tone = (s: Status) => s === 'draft' ? 'gray' : s === 'running' ? 'blue' : 'green';",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags chained ternary with disjunction on the same subject",
      code: "type Status = 'draft' | 'queued' | 'running' | 'failed'; export const tone = (s: Status) => (s === 'draft' || s === 'queued') ? 'gray' : s === 'running' ? 'blue' : 'red';",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags reversed literal comparisons",
      code: "type Mode = 'fast' | 'balanced' | 'thorough'; export const timeout = (mode: Mode) => 'fast' === mode ? 100 : 'balanced' === mode ? 500 : 2000;",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags nullable 3-member union when a non-null literal is absorbed",
      code: "type Mode = 'fast' | 'balanced' | 'thorough' | null; export const timeout = (mode: Mode) => mode === 'fast' ? 100 : mode === 'balanced' ? 500 : 2000;",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
    {
      name: "flags numeric literal union ternary chain",
      code: "type Priority = 1 | 2 | 3; export const label = (p: Priority) => p === 1 ? 'High' : p === 2 ? 'Medium' : 'Low';",
      errors: [{ messageId: "nonExhaustiveBranch" }],
    },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-non-exhaustive-union-branch"])).resolves.toBeGreaterThan(0);
});
