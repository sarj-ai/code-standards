// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-redundant-or-conflicting-tailwind.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const COMPONENT = "/repo/src/components/panel.tsx";

ruleTester({ lang: "tsx" }).run("no-redundant-or-conflicting-tailwind", rule, {
  valid: [
    { name: "accepts different responsive variants", code: '<div className="p-4 sm:p-2 md:p-6" />', filename: COMPONENT },
    { name: "accepts orthogonal padding axes", code: '<div className="p-2 px-4 pt-6" />', filename: COMPONENT },
    { name: "accepts font-size alongside text-color and text-align", code: '<p className="text-sm text-muted-foreground text-center" />', filename: COMPONENT },
    { name: "accepts conditional overrides in cn", code: '<div className={cn("p-2", compact && "p-1")} />', filename: COMPONENT },
    { name: "accepts mutually exclusive ternary branches", code: '<div className={active ? "hidden" : "flex"} />', filename: COMPONENT },
    { name: "accepts cva base overridden by variant", code: 'cva("p-4 text-sm", { variants: { size: { sm: "p-2 text-xs" } } })', filename: COMPONENT },
    { name: "accepts width alongside max-width", code: '<div className="w-full max-w-md min-w-0" />', filename: COMPONENT },
    { name: "ignores test files", code: '<div className="flex flex p-2 p-4" />', filename: "/repo/src/components/panel.test.tsx" },
  ],
  invalid: [
    {
      name: "autofixes exact duplicate class in literal",
      code: '<div className="flex items-center flex" />',
      output: '<div className="flex items-center" />',
      filename: COMPONENT,
      errors: [{ messageId: "duplicateClass", data: { utility: "flex" } }],
    },
    {
      name: "autofixes multiple duplicates in one literal",
      code: '<div className="flex p-2 flex p-2" />',
      output: '<div className="flex p-2" />',
      filename: COMPONENT,
      errors: [
        { messageId: "duplicateClass", data: { utility: "flex" } },
        { messageId: "duplicateClass", data: { utility: "p-2" } },
      ],
    },
    {
      name: "flags conflicting padding on same variant",
      code: '<div className="p-2 p-4" />',
      filename: COMPONENT,
      errors: [{ messageId: "conflictingClasses", data: { first: "p-2", second: "p-4" } }],
    },
    {
      name: "flags conflicting width, font-size, display, and justify",
      code: '<div className="w-full w-1/2 text-sm text-lg hidden flex justify-start justify-between" />',
      filename: COMPONENT,
      errors: [
        { messageId: "conflictingClasses", data: { first: "w-full", second: "w-1/2" } },
        { messageId: "conflictingClasses", data: { first: "text-sm", second: "text-lg" } },
        { messageId: "conflictingClasses", data: { first: "hidden", second: "flex" } },
        { messageId: "conflictingClasses", data: { first: "justify-start", second: "justify-between" } },
      ],
    },
    {
      name: "flags conflicting utilities sharing identical variant prefix",
      code: '<div className="sm:block sm:inline-block" />',
      filename: COMPONENT,
      errors: [{ messageId: "conflictingClasses", data: { first: "sm:block", second: "sm:inline-block" } }],
    },
    {
      name: "flags duplicate and conflict across unconditional cn string args",
      code: '<div className={cn("flex p-2", "flex p-4")} />',
      filename: COMPONENT,
      errors: [
        { messageId: "duplicateClass", data: { utility: "flex" } },
        { messageId: "conflictingClasses", data: { first: "p-2", second: "p-4" } },
      ],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-redundant-or-conflicting-tailwind"])).resolves.toBeGreaterThan(0);
});
