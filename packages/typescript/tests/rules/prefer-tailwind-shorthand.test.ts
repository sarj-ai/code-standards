import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-tailwind-shorthand.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const TEMP_ROOT = mkdtempSync(join(tmpdir(), "sarj-tw-shorthand-"));
const V4_DIR = join(TEMP_ROOT, "v4");
const V3_DIR = join(TEMP_ROOT, "v3");
mkdirSync(V4_DIR, { recursive: true });
mkdirSync(V3_DIR, { recursive: true });
writeFileSync(join(V4_DIR, "package.json"), JSON.stringify({ dependencies: { tailwindcss: "^4.1.0" } }));
writeFileSync(join(V3_DIR, "package.json"), JSON.stringify({ dependencies: { tailwindcss: "^3.4.17" } }));
const V4_FILE = join(V4_DIR, "dialog.tsx");
const V3_FILE = join(V3_DIR, "dialog.tsx");

afterAll(() => {
  rmSync(TEMP_ROOT, { recursive: true, force: true });
});

ruleTester({ lang: "tsx" }).run("prefer-tailwind-shorthand", rule, {
  valid: [
    {
      name: "accepts existing shorthand utilities",
      code: '<div className="size-4 p-4 m-2 inset-0 gap-4 overflow-hidden overscroll-contain scale-100" />',
    },
    {
      name: "accepts mismatched axis values",
      code: '<div className="w-4 h-6 px-4 py-2 start-0 end-4 top-2 bottom-4 gap-x-4 gap-y-2" />',
    },
    {
      name: "accepts mismatched variants",
      code: '<div className="w-4 md:h-4 hover:px-2 focus:py-2" />',
    },
    {
      name: "accepts mismatched important modifiers",
      code: '<div className="!w-4 h-4 px-4! py-4" />',
    },
    {
      name: "accepts w-screen h-screen and container widths where size-* does not exist",
      code: '<main className="w-screen h-screen w-sm h-sm w-dvh h-dvh w-lh h-lh" />',
    },
    {
      name: "accepts custom non-Tailwind class pairs that share prefixes",
      code: '<div className="top-bar bottom-bar start-icon end-icon left-col right-col" />',
    },
    {
      name: "skips pairs when another same-variant utility touches the same axis group",
      code: '<div className="w-4 h-4 w-6 px-4 py-4 pt-2 scale-x-100 scale-y-100 scale-z-50" />',
    },
    {
      name: "skips tokens glued to template literal expressions",
      code: 'const cls = cn(`min-${a}w-4 h-4`, `w-4 h-4${b}`);',
    },
    {
      name: "ignores non-compositor string literals",
      code: 'const label = "w-4 h-4 px-4 py-4";',
    },
    {
      name: "skips conflicting border-width and corner-radius overlaps",
      code: '<div className="border-t border-b border-t-2 rounded-tl-md rounded-tr-md rounded-card rounded-tl-md rounded-tr-md rounded-t-sm" />',
    },
    {
      name: "skips border color pairs and Tailwind v3 translate pairs",
      filename: V3_FILE,
      code: '<div className="border-t-red-500 border-b-red-500 -translate-x-1/2 -translate-y-1/2 translate-x-[-50%] translate-y-[-50%]" />',
    },
    {
      name: "skips Tailwind v4 translate pair when translate-z or translate-3d is present",
      filename: V4_FILE,
      code: '<div className="translate-x-4 translate-y-4 translate-z-2" />',
    },
  ],
  invalid: [
    {
      name: "collapses w-4 h-4 to size-4",
      code: '<span className="flex h-4 w-4 items-center" />',
      output: '<span className="flex size-4 items-center" />',
      errors: [{ messageId: "preferShorthand", data: { shorthand: "size-4", classes: "h-4 w-4" } }],
    },
    {
      name: "collapses w-full h-full and arbitrary size with spread props",
      code: '<div className="h-full w-full bg-background" {...props} />',
      output: '<div className="size-full bg-background" {...props} />',
      errors: [{ messageId: "preferShorthand", data: { shorthand: "size-full", classes: "h-full w-full" } }],
    },
    {
      name: "collapses px/py while preserving responsive override on another variant",
      code: '<section className="flex flex-col px-4 py-4 sm:px-6" />',
      output: '<section className="flex flex-col p-4 sm:px-6" />',
      errors: [{ messageId: "preferShorthand", data: { shorthand: "p-4", classes: "px-4 py-4" } }],
    },
    {
      name: "collapses 4-way inset and 3-way padding in one pass",
      code: '<div className="absolute top-0 bottom-0 start-0 end-0 pt-2 pb-2 px-2" />',
      output: '<div className="absolute inset-0 p-2" />',
      errors: [
        {
          messageId: "preferShorthand",
          data: { shorthand: "inset-0 p-2", classes: "top-0 bottom-0 start-0 end-0 pt-2 pb-2 px-2" },
        },
      ],
    },
    {
      name: "collapses start/end while keeping orthogonal top-0 and Tailwind v4 inset-ring",
      code: '<div className="absolute top-0 end-0 start-0 inset-ring-1" />',
      output: '<div className="absolute top-0 inset-x-0 inset-ring-1" />',
      errors: [{ messageId: "preferShorthand", data: { shorthand: "inset-x-0", classes: "end-0 start-0" } }],
    },
    {
      name: "collapses variant-prefixed and negative pairs inside cn()",
      code: 'const cls = cn("lg:top-4 lg:bottom-4 lg:start-4", "-mx-2 -my-2");',
      output: 'const cls = cn("lg:inset-y-4 lg:start-4", "-m-2");',
      errors: [
        { messageId: "preferShorthand", data: { shorthand: "lg:inset-y-4", classes: "lg:top-4 lg:bottom-4" } },
        { messageId: "preferShorthand", data: { shorthand: "-m-2", classes: "-mx-2 -my-2" } },
      ],
    },
    {
      name: "collapses gap, overflow, overscroll, scale, scroll padding/margin, and important modifiers",
      code: '<div className="gap-x-4 gap-y-4 overflow-x-hidden overflow-y-hidden overscroll-x-contain overscroll-y-contain !w-[18px] !h-[18px] scroll-px-2 scroll-py-2" />',
      output: '<div className="gap-4 overflow-hidden overscroll-contain !size-[18px] scroll-p-2" />',
      errors: [{ messageId: "preferShorthand" }],
    },
    {
      name: "collapses inside template literal quasi while preserving spacing before interpolation",
      code: 'const el = <div className={`flex w-4 h-4 ${extra}`} />;',
      output: 'const el = <div className={`flex size-4 ${extra}`} />;',
      errors: [{ messageId: "preferShorthand", data: { shorthand: "size-4", classes: "w-4 h-4" } }],
    },
    {
      name: "collapses border-axis pairs while keeping orthogonal border color and style",
      code: '<div className="border-t border-b border-gray-200 border-dashed md:border-s-2 md:border-e-2" />',
      output: '<div className="border-y border-gray-200 border-dashed md:border-x-2" />',
      errors: [
        {
          messageId: "preferShorthand",
          data: { shorthand: "border-y md:border-x-2", classes: "border-t border-b md:border-s-2 md:border-e-2" },
        },
      ],
    },
    {
      name: "collapses 4-side borders and 4-corner radii to single shorthands in one pass",
      code: '<div className="border-t border-b border-s border-e rounded-tl-md rounded-tr-md rounded-bl-md rounded-br-md" />',
      output: '<div className="border rounded-md" />',
      errors: [
        {
          messageId: "preferShorthand",
          data: {
            shorthand: "border rounded-md",
            classes: "border-t border-b border-s border-e rounded-tl-md rounded-tr-md rounded-bl-md rounded-br-md",
          },
        },
      ],
    },
    {
      name: "collapses top and logical start/end corner pairs while preserving disjoint bottom radius",
      code: '<div className="rounded-tl-[5px] rounded-tr-[5px] rounded-b-none" />',
      output: '<div className="rounded-t-[5px] rounded-b-none" />',
      errors: [
        {
          messageId: "preferShorthand",
          data: { shorthand: "rounded-t-[5px]", classes: "rounded-tl-[5px] rounded-tr-[5px]" },
        },
      ],
    },
    {
      name: "collapses Tailwind v4 translate-x and translate-y pairs",
      filename: V4_FILE,
      code: '<div className="fixed top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 md:translate-x-[-50%] md:translate-y-[-50%]" />',
      output: '<div className="fixed top-1/2 left-1/2 -translate-1/2 md:translate-[-50%]" />',
      errors: [
        {
          messageId: "preferShorthand",
          data: {
            shorthand: "-translate-1/2 md:translate-[-50%]",
            classes: "-translate-x-1/2 -translate-y-1/2 md:translate-x-[-50%] md:translate-y-[-50%]",
          },
        },
      ],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-tailwind-shorthand"])).resolves.toBeGreaterThan(0);
});
