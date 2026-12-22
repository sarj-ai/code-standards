// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-space-between-utilities.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const COMPONENT = "/repo/src/components/callback-form.tsx";

ruleTester({ lang: "tsx" }).run("no-space-between-utilities", rule, {
  valid: [
    { name: "accepts flex column gap", code: '<div className="flex flex-col gap-4" />', filename: COMPONENT },
    { name: "accepts grid gap", code: '<div className="grid gap-y-3 gap-x-4" />', filename: COMPONENT },
    { name: "accepts whitespace utilities", code: '<span className="whitespace-nowrap" />', filename: COMPONENT },
    {
      name: "accepts negative overlap, which gap cannot express",
      code: '<div className="flex -space-x-2 rtl:space-x-reverse" />',
      filename: COMPONENT,
    },
    { name: "ignores test files", code: '<div className="space-y-4" />', filename: "/repo/src/components/callback-form.test.tsx" },
  ],
  invalid: [
    {
      name: "flags space-y utility with flex-col gap suggestion",
      code: '<div className="space-y-4" />',
      filename: COMPONENT,
      errors: [
        {
          messageId: "spaceBetween",
          data: { utility: "space-y-4" },
          suggestions: [
            {
              messageId: "replaceWithGap",
              output: '<div className="flex flex-col gap-4" />',
            },
          ],
        },
      ],
    },
    {
      name: "flags space-x utility on flex container with gap-x suggestion",
      code: '<div className="flex items-center space-x-2" />',
      filename: COMPONENT,
      errors: [
        {
          messageId: "spaceBetween",
          data: { utility: "space-x-2" },
          suggestions: [
            {
              messageId: "replaceWithGap",
              output: '<div className="flex items-center gap-x-2" />',
            },
          ],
        },
      ],
    },
    {
      name: "flags positive spacing beside a reverse modifier",
      code: '<div className="flex flex-row-reverse space-x-2 space-x-reverse" />',
      filename: COMPONENT,
      errors: [
        {
          messageId: "spaceBetween",
          data: { utility: "space-x-2" },
          suggestions: [
            {
              messageId: "replaceWithGap",
              output: '<div className="flex flex-row-reverse gap-x-2 space-x-reverse" />',
            },
          ],
        },
      ],
    },
    {
      name: "flags responsive space-y inside cn",
      code: '<div className={cn("p-4", "md:space-y-6")} />',
      filename: COMPONENT,
      errors: [
        {
          messageId: "spaceBetween",
          data: { utility: "md:space-y-6" },
          suggestions: [
            {
              messageId: "replaceWithGap",
              output: '<div className={cn("p-4", "md:flex md:flex-col md:gap-6")} />',
            },
          ],
        },
      ],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-space-between-utilities"])).resolves.toBeGreaterThan(0);
});
