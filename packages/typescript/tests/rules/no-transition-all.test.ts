// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-transition-all.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("no-transition-all", rule, {
  valid: [
    '<button className="transition-colors duration-150" />',
    '<button className="transition-opacity transition-transform" />',
    '<button className="transition-[width,opacity] duration-200" />',
    '<div title="transition-all" />',
    'const card = cva("transition-shadow duration-200");',
    { code: '<button className="transition-all" />', filename: "/repo/src/button.test.tsx" },
  ],
  invalid: [
    {
      code: '<button className="transition-all duration-200" />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: '<div className={cn("rounded-md", active && "motion-safe:transition-all")} />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "motion-safe:transition-all" } }],
    },
    {
      code: 'const chip = clsx({ "transition-all": animated });',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: 'const card = cva("rounded", { variants: { interactive: { true: "transition-all" } } });',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-transition-all"])).resolves.toBeGreaterThan(0);
});
