// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-magic-z-index.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const COMPONENT = "/repo/src/components/sticky-header.tsx";

ruleTester({ lang: "tsx" }).run("no-magic-z-index", rule, {
  valid: [
    { name: "accepts standard Tailwind z-index scale", code: '<header className="sticky top-0 z-20 z-50" />', filename: COMPONENT },
    { name: "accepts z-index backed by CSS custom property", code: '<header className="z-[var(--z-sticky)] [z-index:var(--z-sticky)]" />', filename: COMPONENT },
    { name: "accepts inline zIndex within default maxZIndex", code: "<div style={{ zIndex: 50 }} />", filename: COMPONENT },
    { name: "excludes components/ui overlay primitives", code: '<div className="z-[9999]" style={{ zIndex: 1000 }} />', filename: "/repo/src/components/ui/dialog.tsx" },
    { name: "excludes design-system overlay primitives", code: '<div className="z-[100]" />', filename: "/repo/src/design-system/modal.tsx" },
    { name: "ignores test files", code: '<div className="z-[9999]" />', filename: "/repo/src/components/sticky-header.test.tsx" },
  ],
  invalid: [
    {
      name: "flags arbitrary z-[9999]",
      code: '<header className="sticky top-0 z-[9999]" />',
      filename: COMPONENT,
      errors: [{ messageId: "arbitraryZIndex", data: { utility: "z-[9999]" } }],
    },
    {
      name: "flags arbitrary z-[51] inside cn",
      code: '<div className={cn("fixed", "z-[51]")} />',
      filename: COMPONENT,
      errors: [{ messageId: "arbitraryZIndex", data: { utility: "z-[51]" } }],
    },
    {
      name: "flags high numeric inline zIndex",
      code: "<div style={{ zIndex: 999 }} />",
      filename: COMPONENT,
      errors: [{ messageId: "highInlineZIndex", data: { value: "999", maxZIndex: "50" } }],
    },
    {
      name: "flags high string-encoded inline zIndex",
      code: '<div style={{ zIndex: "100" }} />',
      filename: COMPONENT,
      errors: [{ messageId: "highInlineZIndex", data: { value: "100", maxZIndex: "50" } }],
    },
    {
      name: "flags Tailwind v4 dynamic numeric z-index above maxZIndex and arbitrary z-index property",
      code: '<div className="z-999 sm:z-100 [z-index:9999]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryZIndex", data: { utility: "z-999" } },
        { messageId: "arbitraryZIndex", data: { utility: "sm:z-100" } },
        { messageId: "arbitraryZIndex", data: { utility: "[z-index:9999]" } },
      ],
    },
    {
      name: "flags high template-literal inline zIndex",
      code: "const x = <div style={{ zIndex: `100` }} />;",
      filename: COMPONENT,
      errors: [{ messageId: "highInlineZIndex", data: { value: "100", maxZIndex: "50" } }],
    },
    {
      name: "flags high conditional and logical inline zIndex values",
      code: "<><div style={{ zIndex: isOpen ? 9999 : 1 }} /><span style={{ zIndex: isPinned && 120 }} /></>",
      filename: COMPONENT,
      errors: [
        { messageId: "highInlineZIndex", data: { value: "9999", maxZIndex: "50" } },
        { messageId: "highInlineZIndex", data: { value: "120", maxZIndex: "50" } },
      ],
    },
    {
      name: "respects custom maxZIndex option",
      code: "<div style={{ zIndex: 30 }} />",
      filename: COMPONENT,
      options: [{ maxZIndex: 20 }],
      errors: [{ messageId: "highInlineZIndex", data: { value: "30", maxZIndex: "20" } }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-magic-z-index"])).resolves.toBeGreaterThan(0);
});
