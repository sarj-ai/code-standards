// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-tailwind-important.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const COMPONENT = "/repo/src/components/settings-form.tsx";

ruleTester({ lang: "tsx" }).run("no-tailwind-important", rule, {
  valid: [
    { name: "accepts standard Tailwind utilities", code: '<Button className="h-auto w-full sm:max-w-3xl" />', filename: COMPONENT },
    { name: "accepts arbitrary variant with negation selector", code: '<div className="[&:not(.active)]:opacity-50" />', filename: COMPONENT },
    { name: "accepts content utility containing exclamation mark", code: '<span className="after:content-[\'!\']" />', filename: COMPONENT },
    { name: "accepts arbitrary custom property value", code: '<div className="[--label:hello]" />', filename: COMPONENT },
    { name: "accepts standard inline style without important", code: '<div style={{ padding: "8px", "--token": "foo !important" }} />', filename: COMPONENT },
    { name: "accepts cn without important modifiers", code: 'cn("flex items-center", active && "bg-primary")', filename: COMPONENT },
    { name: "ignores test files", code: '<Button className="h-auto!" />', filename: "/repo/src/components/settings-form.test.tsx" },
    { name: "ignores story files", code: '<Button className="!p-4" />', filename: "/repo/src/components/settings-form.stories.tsx" },
    { name: "ignores non-className strings", code: '<p title="Hello! Important!">{msg}</p>', filename: COMPONENT },
  ],
  invalid: [
    {
      name: "flags v3 prefix important modifier",
      code: '<div className="!p-4 flex" />',
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "!p-4" } }],
    },
    {
      name: "flags v3 variant-prefixed important modifier",
      code: '<SheetContent className="sm:!max-w-3xl" />',
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "sm:!max-w-3xl" } }],
    },
    {
      name: "flags v4 trailing important modifier",
      code: '<Button className="h-auto! w-full" />',
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "h-auto!" } }],
    },
    {
      name: "flags v4 variant trailing important modifier",
      code: '<SheetContent className="sm:max-w-3xl!" />',
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "sm:max-w-3xl!" } }],
    },
    {
      name: "flags important modifier inside cn once",
      code: '<Button className={cn("w-full", "h-auto!")} />',
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "h-auto!" } }],
    },
    {
      name: "flags important modifier inside cva",
      code: 'const variants = cva("base", { variants: { size: { sm: "!px-2" } } });',
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "!px-2" } }],
    },
    {
      name: "flags important modifier inside clsx object keys",
      code: 'clsx({ "p-4!": isOpen })',
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "p-4!" } }],
    },
    {
      name: "flags Tailwind v4 arbitrary property with !important",
      code: '<div className="[display:none!important]" />',
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "[display:none!important]" } }],
    },
    {
      name: "flags variant-prefixed arbitrary property with !important",
      code: '<div className="sm:[padding:8px_!important]" />',
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "sm:[padding:8px_!important]" } }],
    },
    {
      name: "flags inline JSX style string with !important",
      code: '<div style={{ display: "none !important" }} />',
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "display: none !important" } }],
    },
    {
      name: "flags inline JSX style template literal with !important",
      code: "<div style={{ color: `red !important` }} />",
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "color: red !important" } }],
    },
    {
      name: "flags conditional inline JSX style value with !important",
      code: '<div style={{ display: hidden ? "none !important" : undefined }} />',
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "display: none !important" } }],
    },
    {
      name: "flags logical inline JSX style value with !important",
      code: '<div style={{ color: isErr && ("red !important" as string) }} />',
      filename: COMPONENT,
      errors: [{ messageId: "importantModifier", data: { utility: "color: red !important" } }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-tailwind-important"])).resolves.toBeGreaterThan(0);
});
