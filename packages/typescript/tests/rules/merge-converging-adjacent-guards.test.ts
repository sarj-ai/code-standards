import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/merge-converging-adjacent-guards.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const errors = [{ messageId: "mergeConvergingAdjacentGuards" }] as const;

ruleTester().run("merge-converging-adjacent-guards", rule, {
  valid: [
    {
      name: "different exits",
      code: "function f(a: boolean, b: boolean) { if (a) return 1; if (b) return 2; return 3; }",
    },
    {
      name: "non-exiting bodies",
      code: "let n = 0; function f(a: boolean, b: boolean) { if (a) n++; if (b) n++; }",
    },
    {
      name: "else branch",
      code: "function f(a: boolean, b: boolean) { if (a) return 1; if (b) return 1; else return 2; }",
    },
    {
      name: "intervening statement",
      code: "function f(a: boolean, b: boolean) { if (a) return 1; g(); if (b) return 1; return 2; }",
    },
    {
      name: "comment",
      code: "function f(a: boolean, b: boolean) { if (a) return 1;\n  // separate rollout guard\n  if (b) return 1; return 2; }",
    },
    {
      name: "the merged filter converges",
      code: "items.filter((item) => { if ((query && !item.name.includes(query)) || (kind && item.kind !== kind) || (hidden && item.hidden)) return false; return true; });",
    },
  ],
  invalid: [
    {
      name: "return",
      code: "function f(a: boolean, b: boolean) { if (a) return 1; if (b) return 1; return 2; }",
      output: "function f(a: boolean, b: boolean) { if (a || b) return 1; return 2; }",
      errors,
    },
    {
      name: "a braced and a bare body with the same exit merge",
      code: "function f(a: boolean, b: boolean) { if (a) { return 1; } if (b) return 1; return 2; }",
      output: "function f(a: boolean, b: boolean) { if (a || b) { return 1; } return 2; }",
      errors,
    },
    {
      name: "the braces of a later body keep a bare exit from absorbing the next statement",
      code: "function f() { if (a) return\nif (b) { return } g() }",
      output: "function f() { if (a || b) { return } g() }",
      errors,
    },
    {
      name: "undefined returns merge",
      code: "function f() { if (a) return undefined; if (b) { return undefined; } return 1; }",
      output: "function f() { if (a || b) { return undefined; } return 1; }",
      errors,
    },
    {
      name: "a returned variable may need a different narrowed type in each branch",
      code: "function f(value: string | null) { if (a) return value; if (value === null) return value; return 1; }",
      output: null,
      errors,
    },
    {
      name: "loop continue",
      code: "for (const x of xs) { if (x.a) continue; if (x.b) continue; use(x); }",
      output: "for (const x of xs) { if (x.a || x.b) continue; use(x); }",
      errors,
    },
    {
      name: "switch case throw",
      code: "switch (k) { case 1: if (a) throw e; if (b) throw e; break; }",
      output: "switch (k) { case 1: if (a || b) throw e; break; }",
      errors,
    },
    {
      name: "three adjacent filter guards merge in the original short-circuit order",
      code: "items.filter((item) => { if (query && !item.name.includes(query)) return false; if (kind && item.kind !== kind) return false; if (hidden && item.hidden) return false; return true; });",
      output:
        "items.filter((item) => { if ((query && !item.name.includes(query)) || (kind && item.kind !== kind) || (hidden && item.hidden)) return false; return true; });",
      errors,
    },
    {
      name: "two touching runs both fix in the first pass",
      code: "function f() { if (a) return 1;if (b) return 1;if (c) return 2;if (d) return 2; }",
      output: "function f() { if (a || b) return 1;if (c || d) return 2; }",
      errors: [...errors, ...errors],
    },
    {
      name: "equal block bodies with a closed return value merge",
      code: "function f() { if (a) { return [1n, { ok: true }]; } if (b) { return [1n, { ok: true }]; } }",
      output: "function f() { if (a || b) { return [1n, { ok: true }]; } }",
      errors,
    },
    {
      name: "matching tokens on different sides of ASI stay reported",
      code: "function f() { if (a) { return\nvalue(); return; } if (b) { return value(); return; } }",
      output: null,
      errors,
    },
    {
      name: "matching breaks with different targets stay reported",
      code: "function f() { if (a) { while (p()) { break; } return false; } if (b) { while (p()) { break; } return false; } }",
      output: null,
      errors,
    },
    {
      name: "labeled continues with the same target merge",
      code: "outer: for (const x of xs) { if (x.a) continue outer; if (x.b) continue outer; use(x); }",
      output: "outer: for (const x of xs) { if (x.a || x.b) continue outer; use(x); }",
      errors,
    },
    {
      name: "a comment beside a third filter guard blocks the whole run",
      code: "items.filter(item => { if (item.a) return false; if (item.b) return false;\n// Keep this check during rollout.\nif (item.c) return false; return true; });",
      output: null,
      errors,
    },
    {
      name: "a directive on the first guard stays attached",
      code: "function f() {\n// @ts-expect-error -- invalid fixture\nif (a) return false;\nif (b) return false;\nreturn true; }",
      output: null,
      errors,
    },
    {
      name: "tagged templates must keep distinct call sites",
      code: "function f() { if (a) return tag`x`; if (b) return tag`x`; }",
      output: null,
      errors,
    },
    {
      name: "body call may rely on separate overloads under each test",
      code: "declare function read(value: string): boolean; declare function read(value: number): boolean; function f(value: string | number) { if (typeof value === 'string') return read(value); if (typeof value === 'number') return read(value); return false; }",
      output: null,
      errors,
    },
    {
      name: "nested edit cannot create a new outer guard pair",
      code: "function f() { if (a) { if (x) return 1; if (y) return 1; return 2; } if (b) { if (x || y) return 1; return 2; } }",
      output: null,
      errors,
    },
    {
      name: "a nested pair in a test fixes independently of its outer pair",
      code: "function f() { if (g(() => { if (x) return 1; if (y) return 1; return 2; })) return 3; if (b) return 3; }",
      output: "function f() { if (g(() => { if (x || y) return 1; return 2; })) return 3; if (b) return 3; }",
      errors: [...errors, ...errors],
    },
    {
      name: "the outer pair remains manual after the nested test converges",
      code: "function f() { if (g(() => { if (x || y) return 1; return 2; })) return 3; if (b) return 3; }",
      output: null,
      errors,
    },
    {
      name: "loose operands keep their precedence",
      code: "function f(a?: boolean, b?: boolean, c?: boolean) { if (a ?? b) return; if (c ? a : b) return; g(); }",
      output:
        "function f(a?: boolean, b?: boolean, c?: boolean) { if ((a ?? b) || (c ? a : b)) return; g(); }",
      errors,
    },
    {
      name: "TypeScript operands keep formatter-stable grouping",
      code: "function f() { if (x as boolean) return; if (y satisfies boolean) return; }",
      output: "function f() { if ((x as boolean) || (y satisfies boolean)) return; }",
      errors,
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(
    verifyRuleExamples(RULES["merge-converging-adjacent-guards"]),
  ).resolves.toBeGreaterThan(0);
});
