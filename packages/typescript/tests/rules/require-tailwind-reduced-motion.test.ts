import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-tailwind-reduced-motion.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("require-tailwind-reduced-motion", rule, {
  valid: [
    {
      name: "accepts animate-pulse paired with motion-reduce:animate-none",
      code: '<div className="bg-muted animate-pulse rounded-md motion-reduce:animate-none" />',
    },
    {
      name: "accepts animate-spin paired with motion-reduce:animate-none",
      code: '<span className="size-4 animate-spin motion-reduce:animate-none" />',
    },
    {
      name: "accepts animate-ping paired with motion-reduce:hidden",
      code: '<span className="absolute inset-0 animate-ping rounded-full motion-reduce:hidden" />',
    },
    {
      name: "accepts animate-bounce paired with motion-reduce:animate-[none]",
      code: '<span className="size-2 animate-bounce motion-reduce:animate-[none]" />',
    },
    {
      name: "accepts motion-safe prefixed animate-pulse",
      code: '<div className="motion-safe:animate-pulse" />',
    },
    {
      name: "accepts stacked hover:motion-safe prefixed animate-bounce",
      code: '<span className="hover:motion-safe:animate-bounce" />',
    },
    {
      name: "accepts explicit motion-reduce prefixed animation",
      code: '<span className="motion-reduce:animate-pulse" />',
    },
    {
      name: "accepts hover animation guarded by matching hover:motion-reduce:animate-none",
      code: '<div className="hover:animate-bounce hover:motion-reduce:animate-none" />',
    },
    {
      name: "accepts responsive animation guarded by unconditional motion-reduce:animate-none",
      code: '<div className="md:animate-pulse motion-reduce:animate-none" />',
    },
    {
      name: "accepts conditional animate-spin guarded by unconditional cn() argument",
      code: 'const cls = cn("size-4 motion-reduce:animate-none", loading && "animate-spin");',
    },
    {
      name: "accepts conditional animate-spin guarded within the same branch",
      code: 'const cls = cn(loading && "animate-spin motion-reduce:animate-none");',
    },
    {
      name: "accepts ternary animations guarded by outer cn() argument",
      code: 'const cls = cn(loading ? "animate-spin" : "animate-pulse", "motion-reduce:animate-none");',
    },
    {
      name: "accepts cva variant animation guarded in base string",
      code: 'const dot = cva("rounded-full motion-reduce:animate-none", { variants: { live: { true: "animate-ping" } } });',
    },
    {
      name: "accepts tv variant animation guarded in base property",
      code: 'const dot = tv({ base: "motion-reduce:animate-none", variants: { active: { true: "animate-pulse" } } });',
    },
    {
      name: "accepts clsx object key with inline reduced-motion guard",
      code: 'const cls = clsx({ "animate-spin motion-reduce:animate-none": loading });',
    },
    {
      name: "ignores animate-none utility",
      code: '<div className="animate-none" />',
    },
    {
      name: "ignores finite entrance animate-in utility",
      code: '<div className="animate-in fade-in duration-200" />',
    },
    {
      name: "ignores custom animation utility names",
      code: '<div className="animate-fade-in" />',
    },
    {
      name: "ignores finite arbitrary animate-[...] utility",
      code: '<div className="animate-[fade-in_150ms_300ms_forwards]" />',
    },
    {
      name: "ignores arbitrary animate-[...] with custom property containing infinite",
      code: '<div className="animate-[var(--infinite-wave)]" />',
    },
    {
      name: "ignores arbitrary animate-[...] with hyphenated keyframe name containing infinite",
      code: '<div className="animate-[infinite-fade_0.4s_ease-out]" />',
    },
    {
      name: "accepts arbitrary infinite animation paired with motion-reduce:animate-none",
      code: '<span className="inline-block animate-[wiggle_2.8s_ease-in-out_infinite] motion-reduce:animate-none" />',
    },
    {
      name: "accepts motion-safe prefixed arbitrary infinite animation",
      code: '<span className="inline-block motion-safe:animate-[wiggle_2.8s_ease-in-out_infinite]" />',
    },
    {
      name: "accepts arbitrary animation property paired with motion-reduce:[animation:none]",
      code: '<span className="[animation:wiggle_2s_infinite] motion-reduce:[animation:none]" />',
    },
    {
      name: "ignores arbitrary variant selectors matching descendant .animate-spin",
      code: '<div className="max-sm:[&_svg.animate-spin]:me-0 max-sm:[&_svg:not(.animate-spin)]:hidden" />',
    },
    {
      name: "ignores glued template literal interpolation",
      code: '<div className={`animate-pulse${suffix}`} />',
    },
    {
      name: "ignores plain non-className strings",
      code: 'const label = "animate-pulse";',
    },
    {
      name: "skips test files",
      code: '<div className="animate-pulse" />',
      filename: "src/components/spinner.test.tsx",
    },
    {
      name: "skips story files",
      code: '<div className="animate-spin" />',
      filename: "src/components/spinner.stories.tsx",
    },
  ],
  invalid: [
    {
      name: "reports unguarded animate-pulse",
      code: '<div className="bg-muted animate-pulse rounded-md" />',
      errors: [{ messageId: "unguardedAnimation", data: { utility: "animate-pulse" } }],
    },
    {
      name: "reports unguarded animate-spin",
      code: '<span className="size-4 animate-spin" />',
      errors: [{ messageId: "unguardedAnimation", data: { utility: "animate-spin" } }],
    },
    {
      name: "reports unguarded animate-ping",
      code: '<span className="absolute inset-0 animate-ping rounded-full" />',
      errors: [{ messageId: "unguardedAnimation", data: { utility: "animate-ping" } }],
    },
    {
      name: "reports unguarded animate-bounce",
      code: '<span className="size-2 animate-bounce rounded-full" />',
      errors: [{ messageId: "unguardedAnimation", data: { utility: "animate-bounce" } }],
    },
    {
      name: "reports variant-prefixed animation without motion-safe or motion-reduce",
      code: '<div className="hover:animate-bounce" />',
      errors: [{ messageId: "unguardedAnimation", data: { utility: "hover:animate-bounce" } }],
    },
    {
      name: "reports important-modified infinite animation",
      code: '<div className="!animate-pulse" />',
      errors: [{ messageId: "unguardedAnimation", data: { utility: "!animate-pulse" } }],
    },
    {
      name: "reports animation whose guard only applies at a narrower breakpoint",
      code: '<div className="animate-pulse md:motion-reduce:animate-none" />',
      errors: [{ messageId: "unguardedAnimation", data: { utility: "animate-pulse" } }],
    },
    {
      name: "reports conditional animate-spin inside cn() without guard",
      code: 'const cls = cn("size-4", loading && "animate-spin");',
      errors: [{ messageId: "unguardedAnimation", data: { utility: "animate-spin" } }],
    },
    {
      name: "does not let a guard in one ternary branch silence an unguarded sibling branch",
      code: '<div className={cn(loading ? "animate-spin motion-reduce:animate-none" : "animate-pulse")} />',
      errors: [{ messageId: "unguardedAnimation", data: { utility: "animate-pulse" } }],
    },
    {
      name: "does not let a conditional guard protect an unconditional animation",
      code: '<div className={cn("animate-pulse", reduced && "motion-reduce:animate-none")} />',
      errors: [{ messageId: "unguardedAnimation", data: { utility: "animate-pulse" } }],
    },
    {
      name: "reports unguarded cva variant animation",
      code: 'const cls = cva("rounded-full", { variants: { live: { true: "animate-ping" } } });',
      errors: [{ messageId: "unguardedAnimation", data: { utility: "animate-ping" } }],
    },
    {
      name: "reports unguarded clsx object key animation",
      code: 'const cls = clsx({ "animate-spin": loading });',
      errors: [{ messageId: "unguardedAnimation", data: { utility: "animate-spin" } }],
    },
    {
      name: "reports unguarded arbitrary animate-[...infinite...] utility",
      code: '<span className="inline-block animate-[wiggle_2.8s_ease-in-out_infinite]" />',
      errors: [
        {
          messageId: "unguardedAnimation",
          data: { utility: "animate-[wiggle_2.8s_ease-in-out_infinite]" },
        },
      ],
    },
    {
      name: "reports unguarded arbitrary [animation:...infinite...] property",
      code: '<span className="[animation:wiggle_2s_ease-in-out_infinite]" />',
      errors: [
        {
          messageId: "unguardedAnimation",
          data: { utility: "[animation:wiggle_2s_ease-in-out_infinite]" },
        },
      ],
    },
    {
      name: "reports unguarded arbitrary [animation-iteration-count:infinite] property",
      code: '<span className="[animation-iteration-count:infinite]" />',
      errors: [
        {
          messageId: "unguardedAnimation",
          data: { utility: "[animation-iteration-count:infinite]" },
        },
      ],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-tailwind-reduced-motion"])).resolves.toBeGreaterThan(0);
});
