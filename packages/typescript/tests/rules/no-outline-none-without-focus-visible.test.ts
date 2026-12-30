// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-outline-none-without-focus-visible.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

function missingFocusVisible(utility: string) {
  return { messageId: "noOutlineNoneWithoutFocusVisible", data: { utility } };
}

ruleTester({ lang: "tsx" }).run("no-outline-none-without-focus-visible", rule, {
  valid: [
    '<button className="outline-none focus-visible:ring-2 focus-visible:ring-ring" />',
    '<input className="focus:outline-none focus-visible:border-ring" />',
    '<button className="outline-none focus-visible:ring-ring/50" />',
    '<div className="has-[input:focus-visible]:ring-ring/50"><input className="outline-hidden" /></div>',
    '<button className={cn("outline-none rounded-md", "focus-visible:outline-2 focus-visible:outline-ring")} />',
    '<button className="outline-none data-focus-visible:ring-2" />',
    '<button className="disabled:outline-none" />',
    'const field = cva("outline-none focus-visible:ring-[3px]");',
    '<div title="outline-none" />',
    { code: '<button className="outline-none" />', filename: "/repo/src/button.test.tsx" },
    { code: '<button className="outline-none" />', filename: "/repo/src/button.stories.tsx" },
    { code: '<button className="outline-none" />', filename: "/repo/src/generated/button.tsx" },
    {
      code: '// @generated\n<button className="outline-none" />',
      filename: "/repo/src/button.tsx",
    },
    '<button className="focus:outline-hidden focus:ring-2 focus:ring-ring focus:ring-offset-2" />',
    '<div className="outline-hidden focus:bg-accent" />',
    '<div className="outline-none has-[[data-slot=control]:focus-visible]:ring-[3px]" />',
    '<div className="outline-none focus-within:ring-2" />',
    '<div className="outline-none data-highlighted:bg-accent" />',
    `<div className="border-input focus-within:border-ring focus-within:ring-ring/50 focus-within:ring-3">
      <RichTextPlugin contentEditable={<ContentEditable className={cn("focus-visible:outline-none")} />} />
    </div>`,
    '<div tabIndex={-1} className="outline-none" />',
    '<div tabIndex="-1" className="outline-none" />',
    '<DialogPrimitive.Popup className="outline-none" />',
    '<DropdownMenuPrimitive.Positioner className="outline-none" />',
    '<TabsPrimitive.Panel className="outline-none" {...props} />',
    '<CommandPrimitive.Item className="outline-hidden data-selected:bg-muted" {...props} />',
    '<CommandPrimitive.Item className="outline-hidden data-[selected=true]:bg-accent" />',
    '<div role="option" className="outline-hidden aria-selected:bg-accent" />',
    '<div className="[&_.chart-layer]:outline-hidden" {...props} />',
    '<div className="**:data-[slot=link]:focus:outline-none" />',
    '<button className="outline-none" className="outline-none focus-visible:ring-2" />',
    '<button className={clsx({ "outline-none": false })} />',
    '<button style={{ outline: "none" }} className="focus-visible:ring-2" />',
    '<div tabIndex={-1} style={{ outline: 0 }} />',
    '<button style={{ outline: "2px solid currentColor" }} />',
  ],
  invalid: [
    {
      code: '<button className="outline-none rounded-md" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button style={{ transform: x, outline: "none" }} />',
      errors: [missingFocusVisible("outline: none")],
    },
    {
      code: '<input style={{ outline: 0, outlineStyle: "none", outlineWidth: "0px" }} className="px-2" />',
      errors: [
        missingFocusVisible("outline: 0"),
        missingFocusVisible("outlineStyle: none"),
        missingFocusVisible("outlineWidth: 0px"),
      ],
    },
    {
      code: '<input className="focus:outline-0 border" />',
      errors: [missingFocusVisible("focus:outline-0")],
    },
    {
      code: '<button className="outline-none focus-visible:ring-0" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className={cn("rounded-md", active && "outline-none")} />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: 'const field = cva("outline-none px-2");',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className="outline-none" {...props} />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className={cn("rounded-md outline-none", className)} {...props} />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<DialogPrimitive.Close className="outline-none" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<div><ContentEditable className={cn("focus-visible:outline-none")} /></div>',
      errors: [missingFocusVisible("focus-visible:outline-none")],
    },
    {
      code: '<button className="outline-hidden data-selected:bg-muted" />',
      errors: [missingFocusVisible("outline-hidden")],
    },
    {
      code: '<button className="!outline-none" />',
      errors: [missingFocusVisible("!outline-none")],
    },
    {
      code: '<button className="outline-none!" />',
      errors: [missingFocusVisible("outline-none!")],
    },
    {
      code: '<button className="focus:!outline-0" />',
      errors: [missingFocusVisible("focus:!outline-0")],
    },
    {
      code: '<button className="outline-[0]" />',
      errors: [missingFocusVisible("outline-[0]")],
    },
    {
      code: '<button className="outline-[0px]" />',
      errors: [missingFocusVisible("outline-[0px]")],
    },
    {
      code: '<button className="outline-[none]" />',
      errors: [missingFocusVisible("outline-[none]")],
    },
    {
      code: '<button className="[outline:none]" />',
      errors: [missingFocusVisible("[outline:none]")],
    },
    {
      code: '<button className="[outline:0]" />',
      errors: [missingFocusVisible("[outline:0]")],
    },
    {
      code: '<button className="[outline-style:none]" />',
      errors: [missingFocusVisible("[outline-style:none]")],
    },
    {
      code: '<button className="[outline-width:0]" />',
      errors: [missingFocusVisible("[outline-width:0]")],
    },
    {
      code: '<button className="outline-none focus-visible:outline-offset-2" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className="outline-none focus-visible:ring-offset-2" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className="outline-none focus-visible:ring-inset" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className="outline-none focus-visible:ring-transparent" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className="outline-none focus-visible:border-transparent" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className="outline-none focus-visible:ring-ring/0" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className="outline-none focus-visible:border-ring/[0%]" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<div className="has-[input:focus-visible]:bg-accent/0"><input className="outline-hidden" /></div>',
      errors: [missingFocusVisible("outline-hidden")],
    },
    {
      code: '<button className="outline-none focus-visible:bg-transparent" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className="outline-none focus-visible:outline-[0]" />',
      errors: [
        missingFocusVisible("outline-none"),
        missingFocusVisible("focus-visible:outline-[0]"),
      ],
    },
    {
      code: '<button className="outline-none focus-visible:ring-[0px]" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: "<button className={`rounded-md outline-none ${extra}`} />",
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className={`rounded-md ${active ? "outline-none" : ""}`} />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className={customClass || "outline-none"} />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className={clsx({ "outline-none": active })} />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: 'const field = tv({ base: "outline-none" });',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className="outline-none outline-none" />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className={"\\x6futline-none"} />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className={"\\u006futline-none"} />',
      errors: [missingFocusVisible("outline-none")],
    },
    {
      code: '<button className="[outline:0_none]" />',
      errors: [missingFocusVisible("[outline:0_none]")],
    },
    {
      code: '<button style={{ outline: focused ? "0 none" : undefined }} />',
      errors: [missingFocusVisible("outline: 0 none")],
    },
    {
      code: "<button style={{ outlineWidth: hidden && 0 }} />",
      errors: [missingFocusVisible("outlineWidth: 0")],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(
    verifyRuleExamples(RULES["no-outline-none-without-focus-visible"]),
  ).resolves.toBeGreaterThan(0);
});
