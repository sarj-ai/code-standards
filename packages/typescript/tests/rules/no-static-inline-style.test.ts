// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-static-inline-style.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const COMPONENT = "/repo/src/components/progress-bar.tsx";

ruleTester({ lang: "tsx" }).run("no-static-inline-style", rule, {
  valid: [
    { name: "allows CSS custom properties", code: '<div style={{ "--progress": "50%", "--chart-color": "var(--chart-1)" }} />', filename: COMPONENT },
    { name: "allows dynamic runtime geometry", code: '<div style={{ width: `${pct}%`, transform: `translateX(${x}px)` }} />', filename: COMPONENT },
    { name: "allows mixed custom properties and dynamic values", code: '<div style={{ "--progress": pct, width: `${pct}%` }} />', filename: COMPONENT },
    { name: "allows dynamic variable reference", code: "<div style={dynamicStyle} />", filename: COMPONENT },
    { name: "allows spread with static override", code: "<div style={{ ...baseStyle, width: 200 }} />", filename: COMPONENT },
    { name: "allows empty style object", code: "<div style={{}} />", filename: COMPONENT },
    {
      name: "allows conditional with dynamic branch",
      code: '<div style={open ? { width: `${pct}%` } : { width: 0 }} />',
      filename: COMPONENT,
    },
    {
      name: "allows conditional with variable branch",
      code: "<div style={open ? { padding: 8 } : dynamicStyle} />",
      filename: COMPONENT,
    },
    {
      name: "allows conditional with CSS custom property only",
      code: '<div style={open ? { "--progress": "50%" } : undefined} />',
      filename: COMPONENT,
    },
    { name: "ignores test files", code: '<div style={{ width: 200 }} />', filename: "/repo/src/components/progress-bar.test.tsx" },
  ],
  invalid: [
    {
      name: "flags static numeric and string style properties",
      code: '<div style={{ width: 200, marginTop: "12px", color: "#fff" }} />',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags static negative numeric style value",
      code: "<div style={{ marginLeft: -8 }} />",
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags static non-custom property alongside custom property",
      code: '<div style={{ "--progress": pct, padding: "8px" }} />',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags static template literal without expressions",
      code: "<div style={{ width: `200px` }} />",
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags ternary with static style object and undefined",
      code: '<div style={open ? { display: "block" } : undefined} />',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags ternary with undefined and static style object",
      code: "<div style={hidden ? undefined : { opacity: 1 }} />",
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags ternary with two static style objects",
      code: "<div style={open ? { opacity: 1 } : { opacity: 0 }} />",
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags logical-and guarded static style object",
      code: "<div style={active && { padding: 12 }} />",
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags style object with conditional static property values",
      code: '<div style={{ opacity: dimmed ? 0.5 : 1, display: open ? "block" : undefined }} />',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags style object with logical-and static property value",
      code: '<div style={{ pointerEvents: locked && "none" }} />',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-static-inline-style"])).resolves.toBeGreaterThan(0);
});
