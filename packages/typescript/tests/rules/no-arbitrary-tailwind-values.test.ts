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
    { name: "allows custom properties and env after an underscore", code: '<div className="shadow-[0_1px_0_var(--border)] mt-[calc(1rem_+_env(safe-area-inset-top))]" />', filename: COMPONENT },
    { name: "leaves arbitrary z-index values to no-magic-z-index", code: '<div className="z-[60] md:z-[9999]! [z-index:60]" />', filename: COMPONENT },
    { name: "leaves raw colors to prefer-semantic-colors", code: '<div className="bg-[#075e54] hover:text-[rgb(60_60_67/0.6)] border-[#075e54]/30" />', filename: COMPONENT },
    { name: "allows percentages without a named fraction", code: '<div className="max-w-[85%] w-[42%] min-h-[33%] top-[38%] -left-[7%] left-[-7%] inset-x-[10%] ms-[16%] mt-[7%] px-[17%] gap-[2%] space-x-[2%] basis-[30%] top-[120%] [width:85%] [padding-top:17%] [margin-left:16%]" />', filename: COMPONENT },
    { name: "allows math functions of a percentage or viewport unit", code: '<div className="w-[calc(100%-14px)] mx-[calc(50%-50vw)] start-[calc(50%+128px)] pt-[calc(15vh+1rem)] left-[clamp(187px,_50%,_calc(100%_-_187px))]" />', filename: COMPONENT },
    { name: "allows fluid viewport typography and Tailwind v3 background-size syntax", code: '<div className="text-[clamp(10px,2.4vw,14px)] [font-size:clamp(12px,2vw,16px)] bg-[length:10px_15px]" />', filename: COMPONENT },
    { name: "allows sizes, gaps, and padding relative to the font", code: '<div className="h-[1em] w-[0.7em] max-w-[68ch] min-h-[2lh] size-[2ex] gap-[0.18em] gap-x-[1em] pb-[0.3em] [width:1em] [column-gap:1em] [padding:0.2em_0.4em]" />', filename: COMPONENT },
    { name: "allows utilities whose property has no scale", code: `<div className="transform-[matrix(0,1,-1,0,0,0)] origin-[15px_9px] content-['•'] align-[-0.08em] object-[50%_60%] aspect-[1.586/1] aspect-[1.6] col-[2/-1] col-[1/3] row-[2/-1] bg-size-[10px_10px] bg-position-[10px_20px]" />`, filename: COMPONENT },
    { name: "allows image references", code: '<div className="bg-[url(/hero.png)] bg-[image:image-set(hero.png)]" />', filename: COMPONENT },
    { name: "allows configured allow entries", code: '<div className="max-h-[420px]" />', filename: COMPONENT, options: [{ allow: ["max-h-[420px]"] }] },
    { name: "allows custom properties and inherit in arbitrary font-family declarations", code: '<div className="[font-family:var(--font-sans)] [font-family:inherit]" />', filename: COMPONENT },
    { name: "allows non-gradient background properties, raw colors, URLs, keywords, custom gradient-like names, and tokenized gradients", code: '<div className="[background:#fff] [background:rgb(0_0_0)] [background:none] [background-image:none] [background:transparent] [background:currentColor] [background:inherit] [background:var(--surface)] [background-image:url(/hero.png)] [background:my-linear-gradient(#111,#222)] [background:radial-gradient(circle,var(--accent),transparent)] [background-size:10px_10px] [background-position:left_12px_50%]" />', filename: COMPONENT },
    { name: "ignores static constant that is not used in className or a class compositor", code: 'const LABEL = "p-[13px]"; export const text = () => LABEL;', filename: COMPONENT },
    { name: "ignores reassigned local binding used in className", code: 'let cls = "p-[13px]"; cls = "p-4"; export const Box = () => <div className={cls} />;', filename: COMPONENT },
    { name: "handles cyclic local bindings without hanging", code: 'const A: string = cond ? B : "p-4"; const B: string = cond ? A : "flex"; export const Box = () => <div className={A} />;', filename: COMPONENT },
    { name: "ignores reassigned let class map lookup", code: 'let MAP = { primary: "w-[120px]" }; MAP = { primary: "w-32" }; export const Box = () => <div className={cn(MAP[variant])} />;', filename: COMPONENT },
    { name: "ignores non-class object map lookups", code: 'const META = { a: "w-[120px]", b: "p-[13px]" }; export const text = (k: keyof typeof META) => META[k];', filename: COMPONENT },
    { name: "ignores unaccessed sibling properties on chained class map lookups", code: 'const CELL = { a: { cls: "p-4", label: "text-[99px]" } }; export const Box = ({ k }: { k: keyof typeof CELL }) => <div className={cn(CELL[k].cls)} />;', filename: COMPONENT },
    { name: "ignores property keys on dynamic class map lookups", code: 'const VARIANTS = { "w-[120px]": "p-4" }; export const Box = ({ k }: { k: keyof typeof VARIANTS }) => <div className={cn(VARIANTS[k])} />;', filename: COMPONENT },
    { name: "bails out on static lookup shadowed by a later spread or dynamic computed key", code: 'const A = { cls: "w-[120px]", ...rest }; const B = { cls: "h-[40px]", [dyn]: "p-4" }; export const Box = () => <div className={cn(A.cls, B.cls)} />;', filename: COMPONENT },
    { name: "uses only the last matching property on static lookup", code: 'const MAP = { primary: "w-[120px]", primary: "p-4" }; export const Box = () => <div className={cn(MAP.primary)} />;', filename: COMPONENT },
    { name: "treats numeric literal member access as static lookup", code: 'const LEVELS = { 0: "p-4", 1: "w-[120px]" }; const STEP = { 1: { cls: "p-2", label: "text-[99px]" }, 2: { cls: "h-[40px]" } }; export const Box = () => <div className={cn(LEVELS[0], STEP[1].cls)} />;', filename: COMPONENT },
    { name: "handles cyclic object member references without hanging", code: 'const A: Record<string, any> = { self: A, loop: A.loop }; export const Box = ({ k }: { k: string }) => <div className={cn(A[k], A.self, A.loop)} />;', filename: COMPONENT },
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
      name: "flags percentages with a named fraction",
      code: '<div className="w-[50%] w-[100%] max-w-[80%] left-[33.33%] w-[16.6%] h-[8.33%] -left-[25%] left-[-75%] [width:50%]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "w-[50%]" } },
        { messageId: "arbitraryValue", data: { utility: "w-[100%]" } },
        { messageId: "arbitraryValue", data: { utility: "max-w-[80%]" } },
        { messageId: "arbitraryValue", data: { utility: "left-[33.33%]" } },
        { messageId: "arbitraryValue", data: { utility: "w-[16.6%]" } },
        { messageId: "arbitraryValue", data: { utility: "h-[8.33%]" } },
        { messageId: "arbitraryValue", data: { utility: "-left-[25%]" } },
        { messageId: "arbitraryValue", data: { utility: "left-[-75%]" } },
        { messageId: "arbitraryValue", data: { utility: "[width:50%]" } },
      ],
    },
    {
      name: "flags percentages and viewport units outside dimensions",
      code: '<div className="rounded-[42%] translate-x-[92%] mt-[15vh] top-[22vh]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "rounded-[42%]" } },
        { messageId: "arbitraryValue", data: { utility: "translate-x-[92%]" } },
        { messageId: "arbitraryValue", data: { utility: "mt-[15vh]" } },
        { messageId: "arbitraryValue", data: { utility: "top-[22vh]" } },
      ],
    },
    {
      name: "flags math functions of fixed lengths",
      code: '<div className="start-[calc(15rem+1.25rem)] w-[calc(16px*3)]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "start-[calc(15rem+1.25rem)]" } },
        { messageId: "arbitraryValue", data: { utility: "w-[calc(16px*3)]" } },
      ],
    },
    {
      name: "flags font units outside sizes, gaps, and padding and rem values",
      code: '<div className="text-[0.9em] tracking-[0.18em] mt-[1em] w-[13rem] h-[1.6625rem]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "text-[0.9em]" } },
        { messageId: "arbitraryValue", data: { utility: "tracking-[0.18em]" } },
        { messageId: "arbitraryValue", data: { utility: "mt-[1em]" } },
        { messageId: "arbitraryValue", data: { utility: "w-[13rem]" } },
        { messageId: "arbitraryValue", data: { utility: "h-[1.6625rem]" } },
      ],
    },
    {
      name: "flags named values of utilities without a scale",
      code: '<div className="transform-[none] object-[center] origin-[top_left] aspect-[16/9] aspect-[16/10] aspect-[1] col-[span_2] origin-[--transform-origin]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "transform-[none]" } },
        { messageId: "arbitraryValue", data: { utility: "object-[center]" } },
        { messageId: "arbitraryValue", data: { utility: "origin-[top_left]" } },
        { messageId: "arbitraryValue", data: { utility: "aspect-[16/9]" } },
        { messageId: "arbitraryValue", data: { utility: "aspect-[16/10]" } },
        { messageId: "arbitraryValue", data: { utility: "aspect-[1]" } },
        { messageId: "arbitraryValue", data: { utility: "col-[span_2]" } },
        { messageId: "arbitraryValue", data: { utility: "origin-[--transform-origin]" } },
      ],
    },
    {
      name: "flags colors that prefer-semantic-colors does not match",
      code: '<div className="shadow-[0_1px_2px_rgba(0,0,0,0.45)] bg-[color-mix(in_srgb,red_20%,blue)] shadow-[0_0_4px_my-var(--x)]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "shadow-[0_1px_2px_rgba(0,0,0,0.45)]" } },
        { messageId: "arbitraryValue", data: { utility: "bg-[color-mix(in_srgb,red_20%,blue)]" } },
        { messageId: "arbitraryValue", data: { utility: "shadow-[0_0_4px_my-var(--x)]" } },
      ],
    },
    {
      name: "flags flex factors, a flex basis, and raw gradients",
      code: '<div className="flex-[2] flex-[0_1_384px] bg-[linear-gradient(150deg,#111_0%,#222_100%)]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "flex-[2]" } },
        { messageId: "arbitraryValue", data: { utility: "flex-[0_1_384px]" } },
        { messageId: "arbitraryValue", data: { utility: "bg-[linear-gradient(150deg,#111_0%,#222_100%)]" } },
      ],
    },
    {
      name: "flags arbitrary font size",
      code: '<span className="text-[11px]" />',
      filename: COMPONENT,
      errors: [{ messageId: "arbitraryValue", data: { utility: "text-[11px]" } }],
    },
    {
      name: "flags non-viewport clamp font size and named bg-[length:*] keywords",
      code: '<span className="text-[clamp(10px,1rem,14px)] bg-[length:auto] bg-[length:cover]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "text-[clamp(10px,1rem,14px)]" } },
        { messageId: "arbitraryValue", data: { utility: "bg-[length:auto]" } },
        { messageId: "arbitraryValue", data: { utility: "bg-[length:cover]" } },
      ],
    },
    {
      name: "flags arbitrary padding, radius, and inset",
      code: '<div className="p-[13px] rounded-[7px] top-[13px]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "p-[13px]" } },
        { messageId: "arbitraryValue", data: { utility: "rounded-[7px]" } },
        { messageId: "arbitraryValue", data: { utility: "top-[13px]" } },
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
    {
      name: "flags arbitrary font-family property declarations",
      code: `<div className="[font-family:'Inter',sans-serif] [font-family:DIN,_sans-serif] hover:[font-family:Georgia,serif]" />`,
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "[font-family:'Inter',sans-serif]" } },
        { messageId: "arbitraryValue", data: { utility: "[font-family:DIN,_sans-serif]" } },
        { messageId: "arbitraryValue", data: { utility: "hover:[font-family:Georgia,serif]" } },
      ],
    },
    {
      name: "flags arbitrary background and background-image gradient declarations",
      code: '<div className="[background:radial-gradient(circle_at_70%_30%,rgba(182,138,92,0.45),transparent_55%)] [background-image:radial-gradient(circle,#111,transparent),radial-gradient(circle,#222,transparent)] [background:linear-gradient(150deg,#111,#222)] [background-image:repeating-linear-gradient(45deg,transparent_0_4px,rgb(14_32_42/0.05)_4px_8px)] [background:conic-gradient(from_90deg,#111,#222)] [background:repeating-radial-gradient(circle,#111,#222)] [background-image:repeating-conic-gradient(#111_0deg_10deg,#222_10deg_20deg)]" />',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "[background:radial-gradient(circle_at_70%_30%,rgba(182,138,92,0.45),transparent_55%)]" } },
        { messageId: "arbitraryValue", data: { utility: "[background-image:radial-gradient(circle,#111,transparent),radial-gradient(circle,#222,transparent)]" } },
        { messageId: "arbitraryValue", data: { utility: "[background:linear-gradient(150deg,#111,#222)]" } },
        { messageId: "arbitraryValue", data: { utility: "[background-image:repeating-linear-gradient(45deg,transparent_0_4px,rgb(14_32_42/0.05)_4px_8px)]" } },
        { messageId: "arbitraryValue", data: { utility: "[background:conic-gradient(from_90deg,#111,#222)]" } },
        { messageId: "arbitraryValue", data: { utility: "[background:repeating-radial-gradient(circle,#111,#222)]" } },
        { messageId: "arbitraryValue", data: { utility: "[background-image:repeating-conic-gradient(#111_0deg_10deg,#222_10deg_20deg)]" } },
      ],
    },
    {
      name: "flags static local const bindings passed to className and cn and deduplicates repeated uses",
      code: 'const CARD_CLASS = "p-[13px]"; export const Card = () => <><div className={CARD_CLASS} /><div className={cn(CARD_CLASS, "flex")} /></>;',
      filename: COMPONENT,
      errors: [{ messageId: "arbitraryValue", data: { utility: "p-[13px]" } }],
    },
    {
      name: "flags chained local const bindings via cn, template literals, and conditionals",
      code: 'const A = "w-[123px]"; const B = "h-[45px]"; const C = "rounded-[7px]"; const VIA_CN = cn(A); const VIA_TPL = `${B} flex`; const VIA_COND = ok ? C : "p-4"; export const Box = () => <><div className={VIA_CN} /><div className={VIA_TPL} /><div className={VIA_COND} /></>;',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "w-[123px]" } },
        { messageId: "arbitraryValue", data: { utility: "h-[45px]" } },
        { messageId: "arbitraryValue", data: { utility: "rounded-[7px]" } },
      ],
    },
    {
      name: "flags dynamic and static local const class map lookups",
      code: 'const VARIANTS = { primary: "w-[120px]", secondary: "h-[40px]" } as const; const SIZES = { sm: "p-[13px]", lg: "p-[77px]" }; const BRACKET = { primary: "m-[19px]", unused: "top-[88px]" }; const LEVELS = { 0: "p-[99px]", 1: "left-[21px]" }; export const Box = ({ variant }: { variant: keyof typeof VARIANTS }) => <><div className={cn(VARIANTS[variant], SIZES.sm, LEVELS[1])} /><div className={BRACKET["primary"]} /></>;',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "w-[120px]" } },
        { messageId: "arbitraryValue", data: { utility: "h-[40px]" } },
        { messageId: "arbitraryValue", data: { utility: "p-[13px]" } },
        { messageId: "arbitraryValue", data: { utility: "m-[19px]" } },
        { messageId: "arbitraryValue", data: { utility: "left-[21px]" } },
      ],
    },
    {
      name: "flags chained member lookups while ignoring sibling non-class fields and visiting multiple sibling accesses",
      code: 'const CELL = { a: { cls: "w-[120px]", badge: "h-[40px]", label: "text-[99px]" }, b: { cls: "rounded-[7px]", badge: "p-2", label: "p-[88px]" } }; export const Box = ({ k }: { k: keyof typeof CELL }) => <div className={cn(CELL[k].cls, CELL[k].badge)} />;',
      filename: COMPONENT,
      errors: [
        { messageId: "arbitraryValue", data: { utility: "w-[120px]" } },
        { messageId: "arbitraryValue", data: { utility: "h-[40px]" } },
        { messageId: "arbitraryValue", data: { utility: "rounded-[7px]" } },
      ],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-arbitrary-tailwind-values"])).resolves.toBeGreaterThan(0);
});
