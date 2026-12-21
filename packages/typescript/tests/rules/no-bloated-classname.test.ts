// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-bloated-classname.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const COMPONENT = "/repo/src/components/save-bar.tsx";
const FIFTEEN_CLASSES = "flex items-center justify-between gap-4 rounded-lg border bg-card px-4 py-3 text-sm font-medium text-foreground shadow-sm transition-colors hover:bg-accent";

ruleTester({ lang: "tsx" }).run("no-bloated-classname", rule, {
  valid: [
    { name: "accepts concise className", code: '<div className="flex items-center justify-between gap-4 rounded-lg border bg-card px-4 py-3" />', filename: COMPONENT },
    { name: "accepts concise conditional className branches", code: '<div className={active ? "flex items-center gap-2" : "inline-flex items-center gap-1"} />', filename: COMPONENT },
    { name: "allows long strings inside cva definitions", code: `const barVariants = cva("${FIFTEEN_CLASSES}");`, filename: COMPONENT },
    { name: "ignores cva variant builder inside cn", code: `<div className={cn(cva("${FIFTEEN_CLASSES}")())} />`, filename: COMPONENT },
    { name: "ignores statically disabled clsx object keys", code: `<div className={clsx({ "${FIFTEEN_CLASSES}": false })} />`, filename: COMPONENT },
    { name: "ignores truthy strings used only as && conditions", code: `<div className={"${FIFTEEN_CLASSES}" && "gap-2"} />`, filename: COMPONENT },
    { name: "ignores non-compositor helper calls", code: `<div className={formatLabel("${FIFTEEN_CLASSES}")} />`, filename: COMPONENT },
    { name: "excludes components/ui files", code: `<div className="${FIFTEEN_CLASSES}" />`, filename: "/repo/src/components/ui/button.tsx" },
    { name: "excludes design-system files", code: `<div className="${FIFTEEN_CLASSES}" />`, filename: "/repo/src/design-system/card.tsx" },
    { name: "ignores test files", code: `<div className="${FIFTEEN_CLASSES}" />`, filename: "/repo/src/components/save-bar.test.tsx" },
    { name: "respects custom higher limits", code: `<div className="${FIFTEEN_CLASSES}" />`, filename: COMPONENT, options: [{ maxClasses: 20, maxLength: 250 }] },
  ],
  invalid: [
    {
      name: "flags className exceeding default 14 classes",
      code: `<div className="${FIFTEEN_CLASSES}" />`,
      filename: COMPONENT,
      errors: [{ messageId: "bloatedClassName" }],
    },
    {
      name: "flags single bloated string inside cn",
      code: `<div className={cn("${FIFTEEN_CLASSES}", active && "ring-2")} />`,
      filename: COMPONENT,
      errors: [{ messageId: "bloatedClassName" }],
    },
    {
      name: "flags bloated conditional className branch",
      code: `<div className={active ? "${FIFTEEN_CLASSES}" : "text-sm"} />`,
      filename: COMPONENT,
      errors: [{ messageId: "bloatedClassName" }],
    },
    {
      name: "flags bloated logical className branch",
      code: `<div className={active && "${FIFTEEN_CLASSES}"} />`,
      filename: COMPONENT,
      errors: [{ messageId: "bloatedClassName" }],
    },
    {
      name: "flags bloated left alternative in an OR expression",
      code: `<div className={(active ? "${FIFTEEN_CLASSES}" : "") || "gap-2"} />`,
      filename: COMPONENT,
      errors: [{ messageId: "bloatedClassName" }],
    },
    {
      name: "flags bloated left alternative in a nullish coalescing expression",
      code: `<div className={cn((active ? "${FIFTEEN_CLASSES}" : null) ?? "gap-2")} />`,
      filename: COMPONENT,
      errors: [{ messageId: "bloatedClassName" }],
    },
    {
      name: "flags bloated conditional branch inside cn",
      code: `<div className={cn("gap-2", active ? "${FIFTEEN_CLASSES}" : "text-sm")} />`,
      filename: COMPONENT,
      errors: [{ messageId: "bloatedClassName" }],
    },
    {
      name: "flags bloated logical branch inside cn",
      code: `<div className={cn("gap-2", active && "${FIFTEEN_CLASSES}")} />`,
      filename: COMPONENT,
      errors: [{ messageId: "bloatedClassName" }],
    },
    {
      name: "flags bloated string inside clsx array",
      code: `<div className={clsx(["gap-2", "${FIFTEEN_CLASSES}"])} />`,
      filename: COMPONENT,
      errors: [{ messageId: "bloatedClassName" }],
    },
    {
      name: "flags bloated key inside clsx object",
      code: `<div className={clsx({ "${FIFTEEN_CLASSES}": active })} />`,
      filename: COMPONENT,
      errors: [{ messageId: "bloatedClassName" }],
    },
    {
      name: "flags bloated conditional branch inside template className",
      code: `<div className={\`gap-2 \${active ? "${FIFTEEN_CLASSES}" : ""}\`} />`,
      filename: COMPONENT,
      errors: [{ messageId: "bloatedClassName" }],
    },
    {
      name: "flags className exceeding custom maxLength",
      code: '<div className="flex items-center justify-between gap-4 rounded-lg border bg-card" />',
      filename: COMPONENT,
      options: [{ maxLength: 40 }],
      errors: [{ messageId: "bloatedClassName" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-bloated-classname"])).resolves.toBeGreaterThan(0);
});
