// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-outline-none-without-focus-visible.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("no-outline-none-without-focus-visible", rule, {
  valid: [
    '<button className="outline-none focus-visible:ring-2 focus-visible:ring-ring" />',
    '<input className="focus:outline-none focus-visible:border-ring" />',
    '<button className={cn("outline-none rounded-md", "focus-visible:outline-2 focus-visible:outline-ring")} />',
    '<button className="outline-none data-focus-visible:ring-2" />',
    '<button className="disabled:outline-none" />',
    'const field = cva("outline-none focus-visible:ring-[3px]");',
    '<div title="outline-none" />',
    { code: '<button className="outline-none" />', filename: "/repo/src/button.test.tsx" },
  ],
  invalid: [
    {
      code: '<button className="outline-none rounded-md" />',
      errors: [{ messageId: "noOutlineNoneWithoutFocusVisible", data: { utility: "outline-none" } }],
    },
    {
      code: '<input className="focus:outline-0 border" />',
      errors: [{ messageId: "noOutlineNoneWithoutFocusVisible", data: { utility: "focus:outline-0" } }],
    },
    {
      code: '<button className="outline-none focus-visible:ring-0" />',
      errors: [{ messageId: "noOutlineNoneWithoutFocusVisible", data: { utility: "outline-none" } }],
    },
    {
      code: '<button className={cn("rounded-md", active && "outline-none")} />',
      errors: [{ messageId: "noOutlineNoneWithoutFocusVisible", data: { utility: "outline-none" } }],
    },
    {
      code: 'const field = cva("outline-none px-2");',
      errors: [{ messageId: "noOutlineNoneWithoutFocusVisible", data: { utility: "outline-none" } }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(
    verifyRuleExamples(RULES["no-outline-none-without-focus-visible"]),
  ).resolves.toBeGreaterThan(0);
});
