// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-space-between-utilities.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const COMPONENT = "/repo/src/components/callback-form.tsx";

function spaceBetween(utility: string, output: string) {
  return { messageId: "spaceBetween", data: { utility }, suggestions: [{ messageId: "replaceWithGap", output }] };
}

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
      errors: [spaceBetween("space-y-4", '<div className="flex flex-col gap-4" />')],
    },
    {
      name: "flags space-x utility on flex container with gap-x suggestion",
      code: '<div className="flex items-center space-x-2" />',
      filename: COMPONENT,
      errors: [spaceBetween("space-x-2", '<div className="flex items-center gap-x-2" />')],
    },
    {
      name: "flags positive spacing beside a reverse modifier",
      code: '<div className="flex flex-row-reverse space-x-2 space-x-reverse" />',
      filename: COMPONENT,
      errors: [spaceBetween("space-x-2", '<div className="flex flex-row-reverse gap-x-2 space-x-reverse" />')],
    },
    ...["hidden space-y-4 lg:block", "space-y-4 lg:inline-block", "flex lg:block space-y-4", "table space-y-4", "contents space-y-4", "flow-root space-y-4", "inline space-y-4", "list-item space-y-4", "inline-table space-y-4", "table-cell space-y-4"].map((classes) => ({
      name: `offers no suggestion beside another display: ${classes}`,
      code: `<div className="${classes}" />`,
      filename: COMPONENT,
      errors: [{ messageId: "spaceBetween" as const, data: { utility: "space-y-4" }, suggestions: [] }],
    })),
    {
      name: "keeps the suggestion when a hidden box becomes a flex box",
      code: '<div className="hidden lg:flex space-x-2" />',
      filename: COMPONENT,
      errors: [spaceBetween("space-x-2", '<div className="hidden lg:flex gap-x-2" />')],
    },
    {
      name: "keeps the suggestion when the box is hidden at one width",
      code: '<div className="space-y-4 sm:hidden" />',
      filename: COMPONENT,
      errors: [spaceBetween("space-y-4", '<div className="flex flex-col gap-4 sm:hidden" />')],
    },
    {
      name: "flags responsive space-y inside cn",
      code: '<div className={cn("p-4", "md:space-y-6")} />',
      filename: COMPONENT,
      errors: [spaceBetween("md:space-y-6", '<div className={cn("p-4", "md:flex md:flex-col md:gap-6")} />')],
    },
    {
      name: "offers no suggestion when a sibling cn argument sets another display",
      code: '<div className={cn("space-y-4 overflow-y-auto", selected === null ? "hidden lg:block" : "")} />',
      filename: COMPONENT,
      errors: [{ messageId: "spaceBetween", data: { utility: "space-y-4" }, suggestions: [] }],
    },
    {
      name: "offers no per-token suggestion when responsive space-y pairs appear together",
      code: '<div className="space-y-4 sm:space-y-6" />',
      filename: COMPONENT,
      errors: [
        { messageId: "spaceBetween", data: { utility: "space-y-4" }, suggestions: [] },
        { messageId: "spaceBetween", data: { utility: "sm:space-y-6" }, suggestions: [] },
      ],
    },
    {
      name: "keeps suggestions for mutually exclusive ternary space-y branches",
      code: '<div className={compact ? "space-y-2" : "space-y-4"} />',
      filename: COMPONENT,
      errors: [
        spaceBetween("space-y-2", '<div className={compact ? "flex flex-col gap-2" : "space-y-4"} />'),
        spaceBetween("space-y-4", '<div className={compact ? "space-y-2" : "flex flex-col gap-4"} />'),
      ],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-space-between-utilities"])).resolves.toBeGreaterThan(0);
});
