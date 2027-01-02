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
    { name: "ignores static constant that is not used in className or a class compositor", code: 'const LABEL = "z-[80]"; export const title = () => LABEL;', filename: COMPONENT },
    { name: "ignores reassigned local binding used in className", code: 'let cls = "z-[80]"; cls = "z-10"; export const Box = () => <div className={cls} />;', filename: COMPONENT },
    { name: "treats numeric literal member access as static lookup", code: 'const LEVELS = { 0: "z-10", 1: "z-[999]" }; export const Box = () => <div className={cn(LEVELS[0])} />;', filename: COMPONENT },
    { name: "handles cyclic object member references without hanging", code: 'const A: Record<string, any> = { self: A, loop: A.loop }; export const Box = ({ k }: { k: string }) => <div className={cn(A[k], A.self, A.loop)} />;', filename: COMPONENT },
    { name: "accepts z-index backed by CSS custom property", code: '<header className="z-[var(--z-sticky)] [z-index:var(--z-sticky)]" />', filename: COMPONENT },
    { name: "accepts bracketed numbers up to maxZIndex", code: '<div className="z-[1] z-[50] -z-[1] z-[-1] [z-index:50] sm:!z-[10]" />', filename: COMPONENT },
    { name: "accepts a custom property after an underscore", code: '<div className="z-[calc(1_+_var(--z-sticky))]" />', filename: COMPONENT },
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
      name: "flags static const with arbitrary z-[80] passed to className",
      code: 'const TIP_POPUP = "z-[80] max-w-xs"; export const Tip = () => <div className={TIP_POPUP} />;',
      filename: COMPONENT,
      errors: [{ messageId: "arbitraryZIndex", data: { utility: "z-[80]" } }],
    },
    {
      name: "flags static const with z-60 passed to cn and deduplicates repeated uses",
      code: 'const OVER = "group-has-[[data-slot=dialog]]:z-60"; export const Bar = () => <><div className={cn("flex", OVER)} /><div className={OVER} /></>;',
      filename: COMPONENT,
      errors: [{ messageId: "arbitraryZIndex", data: { utility: "group-has-[[data-slot=dialog]]:z-60" } }],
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
      name: "flags bracketed numbers above maxZIndex and values that are not one number",
      code: '<div className="z-[21] [z-index:21] z-21 z-[calc(1+1)] z-[auto] [z-index:auto]" />',
      filename: COMPONENT,
      options: [{ maxZIndex: 20 }],
      errors: ["z-[21]", "[z-index:21]", "z-21", "z-[calc(1+1)]", "z-[auto]", "[z-index:auto]"].map((utility) => ({ messageId: "arbitraryZIndex", data: { utility } })),
    },
    {
      name: "flags sibling member lookups on the same local const class map",
      code: 'const MAP = { a: "z-[60]", b: "z-[70]" }; const CELL = { x: { cls: "z-[80]", badge: "z-[90]", label: "z-[999]" } }; export const Box = ({ k }: { k: keyof typeof CELL }) => <><div className={cn(MAP.a, MAP.b)} /><div className={cn(CELL[k].cls, CELL[k].badge)} /></>;',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryZIndex", data: { utility: "z-[60]" } },
        { messageId: "arbitraryZIndex", data: { utility: "z-[70]" } },
        { messageId: "arbitraryZIndex", data: { utility: "z-[80]" } },
        { messageId: "arbitraryZIndex", data: { utility: "z-[90]" } },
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
