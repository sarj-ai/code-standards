// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-arbitrary-tailwind-values.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const COMPONENT = "/repo/src/components/analytics-card.tsx";

ruleTester({ lang: "tsx" }).run("no-arbitrary-tailwind-values", rule, {
  valid: [
    { name: "accepts standard scale utilities", code: '<div className="w-30 h-9 text-xs p-3 max-w-xl rounded-md gap-2" />', filename: COMPONENT },
    { name: "allows CSS custom-property bracket tokens", code: '<div className="w-[var(--sidebar-width)] h-[var(--header-height)]" />', filename: COMPONENT },
    { name: "allows Tailwind v4 parenthesized custom properties", code: '<div className="w-(--sidebar-width) h-(--header-height)" />', filename: COMPONENT },
    { name: "allows custom property declarations and CSS variables in arbitrary CSS properties", code: '<div className="[--panel-width:342px] [width:var(--panel-width)] [content-visibility:auto]" />', filename: COMPONENT },
    { name: "allows data, aria, and child attribute selectors", code: '<div className="data-[state=open]:bg-accent aria-[invalid=true]:border-destructive [&_svg]:size-4 [&>*]:p-2" />', filename: COMPONENT },
    { name: "allows default structural grid track prefixes", code: '<div className="grid grid-cols-[200px_1fr] grid-rows-[auto_1fr_auto]" />', filename: COMPONENT },
    { name: "allows explicit transition property names", code: '<header className="transition-[width,height] ease-linear" />', filename: COMPONENT },
    { name: "allows transition properties and timing tokens with no allowed prefixes", code: '<div className={cn("motion-safe:transition-[opacity,_background-color]", "[transition-property:opacity] [transition-duration:var(--duration-fast)]")} />', filename: COMPONENT, options: [{ allowedPrefixes: [] }] },
    { name: "allows env safe-area expressions", code: '<div className="pb-[max(0.75rem,env(safe-area-inset-bottom))]" />', filename: COMPONENT },
    { name: "allows viewport and container relative sizes", code: '<div className="max-h-[70vh] sm:h-[calc(100dvh_-_6rem)] w-[min(20rem,calc(100vw-2rem))] size-[50cqmin]" />', filename: COMPONENT },
    { name: "allows inherited values", code: '<div className="max-h-[inherit] rounded-[inherit]" />', filename: COMPONENT },
    { name: "allows configured allow entries", code: '<div className="max-h-[420px]" />', filename: COMPONENT, options: [{ allow: ["max-h-[420px]"] }] },
    { name: "excludes components/ui primitives", code: '<div className="w-[120px] rounded-[7px]" />', filename: "/repo/src/components/ui/dialog.tsx" },
    { name: "excludes design-system primitives", code: '<div className="text-[11px]" />', filename: "/repo/src/design-system/badge.tsx" },
    { name: "excludes test files", code: '<div className="w-[120px]" />', filename: "/repo/src/components/analytics-card.test.tsx" },
  ],
  invalid: [
    {
      name: "flags arbitrary pixel width",
      code: '<div className="w-[120px]" />',
      filename: COMPONENT,
      errors: [{ messageId: "arbitraryValue", data: { utility: "w-[120px]" } }],
    },
    {
      name: "flags full viewport sizes and viewport units outside sizing utilities",
      code: '<div className="h-[100dvh] w-[100vw] text-[4vw] pt-[15vh]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "h-[100dvh]" } },
        { messageId: "arbitraryValue", data: { utility: "w-[100vw]" } },
        { messageId: "arbitraryValue", data: { utility: "text-[4vw]" } },
        { messageId: "arbitraryValue", data: { utility: "pt-[15vh]" } },
      ],
    },
    {
      name: "flags arbitrary font size",
      code: '<span className="text-[11px]" />',
      filename: COMPONENT,
      errors: [{ messageId: "arbitraryValue", data: { utility: "text-[11px]" } }],
    },
    {
      name: "flags arbitrary padding, radius, and z-index",
      code: '<div className="p-[13px] rounded-[7px] z-[9999]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "p-[13px]" } },
        { messageId: "arbitraryValue", data: { utility: "rounded-[7px]" } },
        { messageId: "arbitraryValue", data: { utility: "z-[9999]" } },
      ],
    },
    {
      name: "flags arbitrary value behind responsive variant in cn",
      code: '<div className={cn("flex", "sm:max-w-[600px]")} />',
      filename: COMPONENT,
      errors: [{ messageId: "arbitraryValue", data: { utility: "sm:max-w-[600px]" } }],
    },
    {
      name: "flags arbitrary transition timing in both Tailwind utility and property forms",
      code: '<div className="duration-[173ms] delay-[37ms] ease-[cubic-bezier(0.2,0,0,1)] [transition-duration:173ms] hover:[transition-delay:37ms] [transition-timing-function:cubic-bezier(0.2,0,0,1)]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "duration-[173ms]" } },
        { messageId: "arbitraryValue", data: { utility: "delay-[37ms]" } },
        { messageId: "arbitraryValue", data: { utility: "ease-[cubic-bezier(0.2,0,0,1)]" } },
        { messageId: "arbitraryValue", data: { utility: "[transition-duration:173ms]" } },
        { messageId: "arbitraryValue", data: { utility: "hover:[transition-delay:37ms]" } },
        { messageId: "arbitraryValue", data: { utility: "[transition-timing-function:cubic-bezier(0.2,0,0,1)]" } },
      ],
    },
    {
      name: "flags arbitrary grid-cols when allowedPrefixes is cleared",
      code: '<div className="grid-cols-[200px_1fr]" />',
      filename: COMPONENT,
      options: [{ allowedPrefixes: [] }],
      errors: [{ messageId: "arbitraryValue", data: { utility: "grid-cols-[200px_1fr]" } }],
    },
    {
      name: "flags Tailwind v4 arbitrary scale CSS property declarations",
      code: '<div className="[padding:14px] hover:[font-size:13px] [width:342px] [border-radius:7px]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "[padding:14px]" } },
        { messageId: "arbitraryValue", data: { utility: "hover:[font-size:13px]" } },
        { messageId: "arbitraryValue", data: { utility: "[width:342px]" } },
        { messageId: "arbitraryValue", data: { utility: "[border-radius:7px]" } },
      ],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-arbitrary-tailwind-values"])).resolves.toBeGreaterThan(0);
});
