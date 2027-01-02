// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-redundant-or-conflicting-tailwind.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const COMPONENT = "/repo/src/components/panel.tsx";

ruleTester({ lang: "tsx" }).run("no-redundant-or-conflicting-tailwind", rule, withDefaults({ filename: COMPONENT }, {
  valid: [
    { name: "accepts different responsive variants", code: '<div className="p-4 sm:p-2 md:p-6" />' },
    { name: "accepts orthogonal padding axes", code: '<div className="p-2 px-4 pt-6" />' },
    { name: "accepts a size utility with a single-axis override", code: '<><div className="size-auto w-full" /><div className="size-4 w-6" /><span className="h-5 size-4" /></>' },
    { name: "accepts font-size alongside text-color and text-align", code: '<p className="text-sm text-muted-foreground text-center" />' },
    { name: "accepts conditional overrides in cn", code: '<div className={cn("p-2", compact && "p-1")} />' },
    { name: "accepts mutually exclusive ternary branches", code: '<div className={active ? "hidden" : "flex"} />' },
    { name: "accepts cva base overridden by variant", code: 'cva("p-4 text-sm", { variants: { size: { sm: "p-2 text-xs" } } })' },
    { name: "accepts width alongside max-width", code: '<div className="w-full max-w-md min-w-0" />' },
    { name: "accepts transition property alongside duration, easing, and behavior", code: '<div className="transition-colors duration-200 ease-out transition-discrete" />' },
    { name: "accepts an arbitrary transition property with a responsive behavior override", code: '<div className="transition-[opacity] transition-normal md:transition-discrete duration-150" />' },
    { name: "accepts object-fit alongside object-position", code: '<img className="object-cover object-center" />' },
    { name: "accepts orthogonal width and height without size", code: '<div className="w-4 h-6 border border-solid border-border tabular-nums lining-nums" />' },
    { name: "accepts font-size without slash alongside leading and grid-cols alongside grid-rows", code: '<div className="text-sm leading-6 grid-cols-2 grid-rows-3 flex-1 order-1 aspect-video delay-150" />' },
    { name: "accepts line-clamp without a display utility, reset on another variant", code: '<><p className="line-clamp-2 overflow-hidden text-sm md:block md:line-clamp-none" /><p className="line-clamp-none block" /></>' },
    { name: "accepts truncate with a different variant override or orthogonal utilities", code: '<><p className="truncate md:whitespace-normal md:overflow-visible" /><p className="truncate text-sm font-medium min-w-0" /></>' },
    { name: "accepts an unrelated custom utility with the line-clamp prefix", code: '<p className="line-clamp-none line-clamp-preview flex" />' },
    {
      name: "ignores utility prefixes and suffixes that touch a template interpolation",
      code: '<><p className={`${prefix}line-clamp-none line-clamp-2`} /><p className={`${"debug-"}line-clamp-none line-clamp-2`} /><p className={`line-clamp-2 line-clamp-none${"-debug"}`} /></>',
    },
    {
      name: "does not split a class on a nonbreaking space",
      code: '<><span className="flex\u00a0flex" /><span className={cn("flex\u00a0flex", "flex")} /></>',
    },
    { name: "ignores test files", code: '<div className="flex flex p-2 p-4" />', filename: "/repo/src/components/panel.test.tsx" },
  ],
  invalid: [
    {
      name: "keeps duplicates whose order a component can depend on",
      code: '<><Card className="px-4 p-2 px-4" /><Card className="flex flex p-2" /></>',
      output: '<><Card className="px-4 p-2 px-4" /><Card className="flex p-2" /></>',
      errors: [{ messageId: "duplicateClass" }, { messageId: "duplicateClass" }],
    },
    {
      name: "autofixes exact duplicate class in literal",
      code: '<div className="flex items-center flex" />',
      output: '<div className="flex items-center" />',
      errors: [{ messageId: "duplicateClass", data: { utility: "flex" } }],
    },
    {
      name: "autofixes multiple duplicates in one literal",
      code: '<div className="flex p-2 flex p-2" />',
      output: '<div className="flex p-2" />',
      errors: [
        { messageId: "duplicateClass", data: { utility: "flex" } },
        { messageId: "duplicateClass", data: { utility: "p-2" } },
      ],
    },
    {
      name: "reports a duplicate when fixing it could change override order",
      code: '<div className={cn("px-4 p-2 px-4")} />',
      output: null,
      errors: [{ messageId: "duplicateClass", data: { utility: "px-4" } }],
    },
    {
      name: "autofixes a duplicate that leaves class order intact",
      code: '<div className={cn("p-2 px-4 px-4")} />',
      output: '<div className={cn("p-2 px-4")} />',
      recursive: true,
      errors: [{ messageId: "duplicateClass", data: { utility: "px-4" } }],
    },
    {
      name: "reports a duplicate without moving a class used by a selector",
      code: '<div className={clsx("flex items-center [&[class^=flex]]:underline flex")} />',
      output: null,
      errors: [{ messageId: "duplicateClass", data: { utility: "flex" } }],
    },
    {
      name: "does not remove adjacent duplicates observed by a class attribute selector",
      code: `<><p className="[&[class$='flex_flex']]:underline flex flex" /><p className={clsx("[&[class$='flex_flex']]:underline", "flex flex")} /><p className="[&[*|class$='flex_flex']]:underline flex flex" /></>`,
      output: null,
      errors: [
        { messageId: "duplicateClass", data: { utility: "flex" } },
        { messageId: "duplicateClass", data: { utility: "flex" } },
        { messageId: "duplicateClass", data: { utility: "flex" } },
      ],
    },
    {
      name: "reports neighboring ASCII-delimited tokens when a class contains a nonbreaking space",
      code: '<><p className={"flex flex custom\u00a0token p-2 p-4"} /><p className={clsx("flex", "flex custom\u00a0token")} /></>',
      output: null,
      errors: [
        { messageId: "duplicateClass", data: { utility: "flex" } },
        { messageId: "conflictingClasses", data: { first: "p-2", second: "p-4" } },
        { messageId: "duplicateClass", data: { utility: "flex" } },
      ],
    },
    {
      name: "reports a complete duplicate before a known empty interpolation",
      code: '<p className={`flex flex${""} ${extra}`} />',
      output: null,
      errors: [{ messageId: "duplicateClass", data: { utility: "flex" } }],
    },
    {
      name: "reports duplicates in clsx object keys without renaming the key",
      code: '<div className={clsx({ "flex items-center flex": true, "flex items-center": false, "items-center flex": false })} />',
      output: null,
      errors: [{ messageId: "duplicateClass", data: { utility: "flex" } }],
    },
    {
      name: "flags conflicting padding on same variant",
      code: '<><div className="p-2 p-4" /><div className={`p-2 p-4${""}`} /></>',
      errors: [
        { messageId: "conflictingClasses", data: { first: "p-2", second: "p-4" } },
        { messageId: "conflictingClasses", data: { first: "p-2", second: "p-4" } },
      ],
    },
    {
      name: "flags conflicting width, font-size, display, and justify",
      code: '<div className="w-full w-1/2 text-sm text-lg hidden flex justify-start justify-between" />',
      errors: [
        { messageId: "conflictingClasses", data: { first: "w-full", second: "w-1/2" } },
        { messageId: "conflictingClasses", data: { first: "text-sm", second: "text-lg" } },
        { messageId: "conflictingClasses", data: { first: "hidden", second: "flex" } },
        { messageId: "conflictingClasses", data: { first: "justify-start", second: "justify-between" } },
      ],
    },
    {
      name: "flags a display utility that disables line-clamp",
      code: '<><p className="line-clamp-2 block" /><p className="md:flex md:line-clamp-[3]" /><p className="line-clamp-2 line-clamp-3" /></>',
      errors: [
        { messageId: "conflictingClasses", data: { first: "line-clamp-2", second: "block" } },
        { messageId: "conflictingClasses", data: { first: "md:flex", second: "md:line-clamp-[3]" } },
        { messageId: "conflictingClasses", data: { first: "line-clamp-2", second: "line-clamp-3" } },
      ],
    },
    {
      name: "flags conflicting utilities sharing identical variant prefix",
      code: '<div className="sm:block sm:inline-block" />',
      errors: [{ messageId: "conflictingClasses", data: { first: "sm:block", second: "sm:inline-block" } }],
    },
    {
      name: "flags a line-clamp reset on the same variant",
      code: '<><p className="line-clamp-2 line-clamp-none" /><p className={cn("md:line-clamp-none", "md:line-clamp-(--lines)")} /><p className={`line-clamp-2 line-clamp-none ${className}`} /></>',
      errors: [
        { messageId: "conflictingClasses", data: { first: "line-clamp-2", second: "line-clamp-none" } },
        { messageId: "conflictingClasses", data: { first: "md:line-clamp-none", second: "md:line-clamp-(--lines)" } },
        { messageId: "conflictingClasses", data: { first: "line-clamp-2", second: "line-clamp-none" } },
      ],
    },
    {
      name: "flags duplicate and conflict across unconditional cn string args",
      code: '<div className={cn("flex p-2", "flex p-4")} />',
      errors: [
        { messageId: "duplicateClass", data: { utility: "flex" } },
        { messageId: "conflictingClasses", data: { first: "p-2", second: "p-4" } },
      ],
    },
    {
      name: "flags conflicting transition, timing, object-fit, select, decoration, and font-style utilities",
      code: '<div className="transition-colors transition-opacity duration-150 duration-300 ease-in ease-out object-cover object-contain select-none select-text underline no-underline italic not-italic" />',
      errors: [
        { messageId: "conflictingClasses", data: { first: "transition-colors", second: "transition-opacity" } },
        { messageId: "conflictingClasses", data: { first: "duration-150", second: "duration-300" } },
        { messageId: "conflictingClasses", data: { first: "ease-in", second: "ease-out" } },
        { messageId: "conflictingClasses", data: { first: "object-cover", second: "object-contain" } },
        { messageId: "conflictingClasses", data: { first: "select-none", second: "select-text" } },
        { messageId: "conflictingClasses", data: { first: "underline", second: "no-underline" } },
        { messageId: "conflictingClasses", data: { first: "italic", second: "not-italic" } },
      ],
    },
    {
      name: "flags competing transition behavior and arbitrary properties",
      code: '<><p className="transition-normal transition-discrete" /><p className="transition-shadow transition-[opacity]" /><p className="md:transition-all md:transition-(--properties)" /></>',
      errors: [
        { messageId: "conflictingClasses", data: { first: "transition-normal", second: "transition-discrete" } },
        { messageId: "conflictingClasses", data: { first: "transition-shadow", second: "transition-[opacity]" } },
        { messageId: "conflictingClasses", data: { first: "md:transition-all", second: "md:transition-(--properties)" } },
      ],
    },
    {
      name: "flags conflicting size shorthands and competing width or height overrides",
      code: '<><div className="size-4 w-6 w-8" /><span className="size-4 h-5 h-6" /><i className="size-4 size-6" /></>',
      errors: [
        { messageId: "conflictingClasses", data: { first: "w-6", second: "w-8" } },
        { messageId: "conflictingClasses", data: { first: "h-5", second: "h-6" } },
        { messageId: "conflictingClasses", data: { first: "size-4", second: "size-6" } },
      ],
    },
    {
      name: "flags conflicting border-style, isolation, overscroll, scroll-behavior, appearance, hyphens, smoothing, table, and numeric-figure utilities",
      code: '<div className="border-solid border-dashed isolate isolation-auto overscroll-contain overscroll-none scroll-auto scroll-smooth appearance-none appearance-auto hyphens-none hyphens-auto antialiased subpixel-antialiased table-auto table-fixed border-collapse border-separate tabular-nums proportional-nums" />',
      errors: [
        { messageId: "conflictingClasses", data: { first: "border-solid", second: "border-dashed" } },
        { messageId: "conflictingClasses", data: { first: "isolate", second: "isolation-auto" } },
        { messageId: "conflictingClasses", data: { first: "overscroll-contain", second: "overscroll-none" } },
        { messageId: "conflictingClasses", data: { first: "scroll-auto", second: "scroll-smooth" } },
        { messageId: "conflictingClasses", data: { first: "appearance-none", second: "appearance-auto" } },
        { messageId: "conflictingClasses", data: { first: "hyphens-none", second: "hyphens-auto" } },
        { messageId: "conflictingClasses", data: { first: "antialiased", second: "subpixel-antialiased" } },
        { messageId: "conflictingClasses", data: { first: "table-auto", second: "table-fixed" } },
        { messageId: "conflictingClasses", data: { first: "border-collapse", second: "border-separate" } },
        { messageId: "conflictingClasses", data: { first: "tabular-nums", second: "proportional-nums" } },
      ],
    },
    {
      name: "flags conflicting flex shorthand, grid tracks, alignment, order, aspect, delay, and slash line-height utilities",
      code: '<div className="flex-1 flex-none grid-cols-2 grid-cols-3 grid-rows-2 grid-rows-4 grid-flow-row grid-flow-col order-1 order-2 aspect-square aspect-video delay-100 delay-200 content-start content-center justify-items-start justify-items-end justify-self-start justify-self-center place-items-start place-items-center text-sm/6 leading-5" />',
      errors: [
        { messageId: "conflictingClasses", data: { first: "flex-1", second: "flex-none" } },
        { messageId: "conflictingClasses", data: { first: "grid-cols-2", second: "grid-cols-3" } },
        { messageId: "conflictingClasses", data: { first: "grid-rows-2", second: "grid-rows-4" } },
        { messageId: "conflictingClasses", data: { first: "grid-flow-row", second: "grid-flow-col" } },
        { messageId: "conflictingClasses", data: { first: "order-1", second: "order-2" } },
        { messageId: "conflictingClasses", data: { first: "aspect-square", second: "aspect-video" } },
        { messageId: "conflictingClasses", data: { first: "delay-100", second: "delay-200" } },
        { messageId: "conflictingClasses", data: { first: "content-start", second: "content-center" } },
        { messageId: "conflictingClasses", data: { first: "justify-items-start", second: "justify-items-end" } },
        { messageId: "conflictingClasses", data: { first: "justify-self-start", second: "justify-self-center" } },
        { messageId: "conflictingClasses", data: { first: "place-items-start", second: "place-items-center" } },
        { messageId: "conflictingClasses", data: { first: "text-sm/6", second: "leading-5" } },
      ],
    },
    {
      name: "flags truncate paired with conflicting or redundant overflow, whitespace, or text-overflow on the same variant",
      code: '<><p className="truncate whitespace-nowrap" /><p className="truncate overflow-hidden" /><p className="truncate text-ellipsis" /><p className="md:whitespace-normal md:truncate" /><p className={cn("truncate", "text-clip")} /></>',
      errors: [
        { messageId: "conflictingClasses", data: { first: "truncate", second: "whitespace-nowrap" } },
        { messageId: "conflictingClasses", data: { first: "truncate", second: "overflow-hidden" } },
        { messageId: "conflictingClasses", data: { first: "truncate", second: "text-ellipsis" } },
        { messageId: "conflictingClasses", data: { first: "md:whitespace-normal", second: "md:truncate" } },
        { messageId: "conflictingClasses", data: { first: "truncate", second: "text-clip" } },
      ],
    },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-redundant-or-conflicting-tailwind"])).resolves.toBeGreaterThan(0);
});
