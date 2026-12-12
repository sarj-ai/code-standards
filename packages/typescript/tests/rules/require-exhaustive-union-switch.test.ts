import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-exhaustive-union-switch.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, RuleTester, ruleTester, typed } from "./_tester.js";

const RULE_TESTER = ruleTester({ cwd: FIXTURES });

new RuleTester({ eslintCompat: true, languageOptions: { parserOptions: { lang: "ts" } } }).run(
  "require-exhaustive-union-switch without type information",
  rule,
  {
    valid: [
      {
        name: "skips cleanly without type information",
        code: 'declare const kind: "a" | "b"; switch (kind) { case "a": break; case "b": break; }',
        settings: { sarj: { typeAware: false } },
      },
    ],
    invalid: [],
  },
);

RULE_TESTER.run(
  "require-exhaustive-union-switch",
  rule,
  typed({
    valid: [
      {
        name: "accepts switch with default assertNever",
        code: 'function assertNever(v: never): never { throw new Error(String(v)); } export function f(k: "a" | "b"): number { switch (k) { case "a": return 1; case "b": return 2; default: return assertNever(k); } }',
      },
      {
        name: "accepts switch with default satisfies never witness",
        code: 'export function f(k: "a" | "b"): number { switch (k) { case "a": return 1; case "b": return 2; default: { void (k satisfies never); return 0; } } }',
      },
      {
        name: "accepts switch with trailing assertNever witness",
        code: 'function assertNever(v: never): never { throw new Error(String(v)); } export function f(k: "a" | "b"): number { switch (k) { case "a": return 1; case "b": return 2; } return assertNever(k); }',
      },
      {
        name: "accepts switch with documented fallback default",
        code: 'export function f(k: "a" | "b"): number { switch (k) { case "a": return 1; case "b": return 2; default: /* defensive fallback for older API payloads */ return 0; } }',
      },
      {
        name: "ignores open string discriminant without default",
        code: 'export function f(k: string): number { switch (k) { case "a": return 1; } return 0; }',
      },
      {
        name: "ignores plain boolean switch",
        code: "export function f(flag: boolean): number { switch (flag) { case true: return 1; case false: return 0; } }",
      },
      {
        name: "ignores intentional partial switch over a finite union without default",
        code: 'export function f(k: "a" | "b" | "c"): number { switch (k) { case "a": return 1; } return 0; }',
      },
      {
        name: "leaves empty default to require-assert-never",
        code: 'declare const k: "a" | "b"; switch (k) { case "a": break; case "b": break; default: break; }',
      },
    ],
    invalid: [
      {
        name: "reports finite union switch omitting default",
        code: 'export function f(k: "a" | "b"): number { switch (k) { case "a": return 1; case "b": return 2; } }',
        errors: [{ messageId: "missingDefault" }],
      },
      {
        name: "reports discriminated union switch omitting default",
        code: 'type Event = { readonly kind: "start" } | { readonly kind: "stop" }; export function f(e: Event): number { switch (e.kind) { case "start": return 1; case "stop": return 2; } }',
        errors: [{ messageId: "missingDefault" }],
      },
      {
        name: "reports exhaustive union switch with undocumented silent fallback default",
        code: 'export function f(k: "a" | "b"): number { switch (k) { case "a": return 1; case "b": return 2; default: return 0; } }',
        errors: [{ messageId: "silentFallbackDefault" }],
      },
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-exhaustive-union-switch"])).resolves.toBeGreaterThan(0);
});
