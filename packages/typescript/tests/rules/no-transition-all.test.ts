// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-transition-all.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("no-transition-all", rule, {
  valid: [
    '<button className="transition duration-150" />',
    '<button className="transition-none" />',
    '<button className="transition-colors duration-150" />',
    '<button className="transition-opacity transition-transform" />',
    '<button className="transition-[width,opacity] duration-200" />',
    '<button className="transition-[var(--all)]" />',
    '<button className="transition-[--all]" />',
    '<button className="transition-[my_all_prop]" />',
    '<button className="transition-[color,box-shadow]" />',
    '<button className="[transition:opacity_200ms_ease]" />',
    '<button className="[transition:var(--all)_200ms]" />',
    '<div style={{ transform: x, transition: "opacity 200ms ease" }} />',
    '<div style={{ transitionProperty: "opacity, transform" }} />',
    '<div style={{ transition: "var(--all) 200ms ease" }} />',
    '<div className="transition-all" className="transition-colors" />',
    '<div title="transition-all" />',
    'const panel = "transition-all"; <div title={panel} />;',
    'const panel = "transition-[height,opacity]"; <div className={panel} />;',
    'const panel = "transition-all"; function render(panel: string) { return <div className={panel} />; }',
    'let panel = "transition-all"; panel = "transition-opacity"; <div className={panel} />;',
    'const panel = "transition-all"; <div className={panel} className="transition-opacity" />;',
    'const chip = clsx({ "transition-all": false });',
    'const card = cva("transition-shadow duration-200");',
    { code: '<button className="transition-all" />', filename: "/repo/src/button.test.tsx" },
    { code: '<button className="transition-all" />', filename: "/repo/src/button.stories.tsx" },
    { code: '<button className="transition-all" />', filename: "/repo/src/generated/button.tsx" },
    '// @generated\nexport const x = <button className="transition-all" />;',
  ],
  invalid: [
    {
      code: '<button className="transition-all duration-200" />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: 'const panel = "transition-all duration-200"; <div className={panel} />; <section className={panel} />;',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" }, column: 15 }],
    },
    {
      code: 'const panel = `motion-safe:transition-all` as const; const alias = panel; <div className={alias} />;',
      errors: [{ messageId: "noTransitionAll", data: { utility: "motion-safe:transition-all" } }],
    },
    {
      code: '<button className="transition-all duration-200" {...props} />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: '<button className={cn("rounded-md transition-all", className)} {...props} />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: '<div className={cn("rounded-md", active && "motion-safe:transition-all")} />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "motion-safe:transition-all" } }],
    },
    {
      code: '<button className="!transition-all" />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "!transition-all" } }],
    },
    {
      code: '<button className="transition-all!" />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all!" } }],
    },
    {
      code: '<button className="hover:!transition-all" />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "hover:!transition-all" } }],
    },
    {
      code: '<button className="transition-[all]" />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-[all]" } }],
    },
    {
      code: '<button className="hover:transition-[opacity,_all]" />',
      errors: [
        { messageId: "noTransitionAll", data: { utility: "hover:transition-[opacity,_all]" } },
      ],
    },
    {
      code: '<button className="[transition:all_200ms_ease]" />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "[transition:all_200ms_ease]" } }],
    },
    {
      code: '<button className="hover:[transition-property:opacity,all]" />',
      errors: [
        {
          messageId: "noTransitionAll",
          data: { utility: "hover:[transition-property:opacity,all]" },
        },
      ],
    },
    {
      code: '<div className={`rounded ${active ? "transition-all" : ""}`} />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: '<div className={customClass || "transition-all"} />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: '<div className="transition-all transition-all" />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: 'const chip = clsx({ "transition-all": animated });',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: 'const card = cva("rounded", { variants: { interactive: { true: "transition-all" } } });',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: 'const panel = tv({ base: "transition-all" });',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: '<button className={"\\x74ransition-all"} />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: '<button className={"\\u0074ransition-all"} />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition-all" } }],
    },
    {
      code: '<div style={{ transform: x, transition: "all 200ms ease" }} />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition: all 200ms ease" } }],
    },
    {
      code: '<div style={{ transitionProperty: "opacity, all" }} />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transitionProperty: opacity, all" } }],
    },
    {
      code: "const el = <div style={{ transition: `all 150ms` }} />;",
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition: all 150ms" } }],
    },
    {
      code: '<div style={{ transition: active ? "all 200ms ease" : "none" }} />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transition: all 200ms ease" } }],
    },
    {
      code: '<div style={{ transitionProperty: enabled && ("all" as string) }} />',
      errors: [{ messageId: "noTransitionAll", data: { utility: "transitionProperty: all" } }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-transition-all"])).resolves.toBeGreaterThan(0);
});
