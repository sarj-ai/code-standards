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
  ],
  invalid: [
    {
      name: "return",
      code: "function f(a: boolean, b: boolean) { if (a) return 1; if (b) return 1; return 2; }",
      output: "function f(a: boolean, b: boolean) { if (a || b) return 1; return 2; }",
      errors,
    },
    {
      name: "block and bare bodies",
      code: "function f(a: boolean, b: boolean) { if (a) { return 1; } if (b) return 1; return 2; }",
      output: "function f(a: boolean, b: boolean) { if (a || b) { return 1; } return 2; }",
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
      name: "three guards report once",
      code: "function f(a: boolean, b: boolean, c: boolean) { if (a) return; if (b) return; if (c) return; g(); }",
      output:
        "function f(a: boolean, b: boolean, c: boolean) { if (a || b) return; if (c) return; g(); }",
      errors,
    },
    {
      name: "loose operands keep their precedence",
      code: "function f(a?: boolean, b?: boolean, c?: boolean) { if (a ?? b) return; if (c ? a : b) return; g(); }",
      output:
        "function f(a?: boolean, b?: boolean, c?: boolean) { if ((a ?? b) || (c ? a : b)) return; g(); }",
      errors,
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(
    verifyRuleExamples(RULES["merge-converging-adjacent-guards"]),
  ).resolves.toBeGreaterThan(0);
});
