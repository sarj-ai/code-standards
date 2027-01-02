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
    { name: "allows an imported style", code: 'import { BOX } from "./box"; const V = () => <div style={BOX} />;', filename: COMPONENT },
    { name: "allows an exported constant", code: 'export const BOX = { width: 200 }; const V = () => <div style={BOX} />;', filename: COMPONENT },
    { name: "allows a constant exported by name", code: 'const BOX = { width: 200 }; const V = () => <div style={BOX} />; export { BOX };', filename: COMPONENT },
    { name: "allows a constant that is changed", code: 'const BOX = { width: 200 }; BOX.width = size; const V = () => <div style={BOX} />;', filename: COMPONENT },
    { name: "allows a constant that is spread", code: 'const BOX = { width: 200 }; const V = () => <><div style={BOX} /><div style={{ ...BOX, height }} /></>;', filename: COMPONENT },
    { name: "allows a constant that is passed on", code: 'const BOX = { width: 200 }; measure(BOX); const V = () => <div style={BOX} />;', filename: COMPONENT },
    { name: "allows a constant that is another prop", code: 'const BOX = { width: 200 }; const V = () => <Card style={BOX} contentStyle={BOX} />;', filename: COMPONENT },
    { name: "allows a constant typed for something else", code: 'const BOX: MotionStyle = { width: 200 }; const V = () => <div style={BOX} />;', filename: COMPONENT },
    { name: "allows a constant cast to something else", code: 'const BOX = { width: 200 } satisfies BoxSize; const V = () => <div style={BOX} />;', filename: COMPONENT },
    { name: "allows a reassigned variable", code: 'let box = { width: 200 }; box = other; const V = () => <div style={box} />;', filename: COMPONENT },
    { name: "allows a dynamic constant", code: 'const V = ({ pct }) => { const box = { width: `${pct}%` }; return <div style={box} />; };', filename: COMPONENT },
    { name: "allows a dynamic scalar constant and arithmetic with runtime input", code: 'const STEP = 10; const V = ({ index, getColor }) => { const c = getColor(); return <><div style={{ color: c }} /><div style={{ top: index * STEP }} /></>; };', filename: COMPONENT },
    { name: "allows a reassigned scalar binding", code: 'let h = 54; h = compute(); const V = () => <div style={{ marginTop: h }} />;', filename: COMPONENT },
    { name: "allows a constant of custom properties", code: 'const VARS = { "--size": "1px" }; const V = () => <div style={VARS} />;', filename: COMPONENT },
    { name: "allows a destructured value", code: 'const { box } = { box: { width: 200 } }; const V = () => <div style={box} />;', filename: COMPONENT },
    { name: "allows a function parameter with a default", code: 'const V = (box = { width: 200 }) => <div style={box} />;', filename: COMPONENT },
    { name: "allows dynamic member accesses on props, computed keys, optional chains, and imports", code: 'import { IMP } from "./c"; const COLORS = { red: "#ff0000" } as const; const V = (props: { color: string; key: keyof typeof COLORS }) => <><div style={{ color: props.color }} /><div style={{ color: COLORS[props.key] }} /><div style={{ color: COLORS?.red }} /><div style={{ color: IMP.red }} /></>;', filename: COMPONENT },
    { name: "allows getter properties on local const objects", code: 'const COLORS = { get red() { return "#ff0000"; } }; const V = () => <div style={{ color: COLORS.red }} />;', filename: COMPONENT },
    { name: "allows member access on objects mutated via assignment, nested assignment, delete, Object.assign, or Reflect.set", code: 'const A = { red: "#f00" }; A.red = x; const B = { nested: { red: "#f00" } }; B.nested.red = x; const C = { red: "#f00" }; delete C.red; const D = { red: "#f00" }; Object.assign(D, extra); const E = { red: "#f00" }; Reflect.set(E, "red", x); const V = () => <><div style={{ color: A.red }} /><div style={{ color: B.nested.red }} /><div style={{ color: C.red }} /><div style={{ color: D.red }} /><div style={{ color: E.red }} /></>;', filename: COMPONENT },
    { name: "allows member access when object escapes to a helper, mutated alias, destructured/aliased sub-object, mutated container, conditional target, shallow copy of nested object, or mutable export", code: 'const A = { red: "#f00" }; applyOverrides(A, overrides); const B = { red: "#f00" }; const active = B; active.red = "#c00"; const C = { colors: { red: "#f00" } }; const { colors } = C; colors.red = x; const D = { colors: { red: "#f00" } }; const sub = D.colors; sub.red = x; const E = { red: "#f00" }; const theme = { palette: E }; theme.palette.red = x; const F = { red: "#f00" }; (cond ? F : other).red = x; const G = { colors: { red: "#f00" } }; const copy = Object.assign({}, G); copy.colors.red = x; export const H = { red: "#f00" }; const V = () => <><div style={{ color: A.red }} /><div style={{ color: B.red }} /><div style={{ color: C.colors.red }} /><div style={{ color: D.colors.red }} /><div style={{ color: E.red }} /><div style={{ color: F.red }} /><div style={{ color: G.colors.red }} /><div style={{ color: H.red }} /></>;', filename: COMPONENT },
    { name: "allows member access when a later spread, dynamic computed key, or dynamic duplicate key can override it", code: 'const A = { red: "#f00", ...overrides }; const B = { ...defaults, blue: "#00f" }; const C = { red: "#f00", [k]: x }; const D = { red: "#f00", red: x }; const V = () => <><div style={{ color: A.red }} /><div style={{ color: B.red }} /><div style={{ color: C.red }} /><div style={{ color: D.red }} /></>;', filename: COMPONENT },
    { name: "allows self-referential and reassigned object member accesses without hanging", code: 'const LOOP = { x: LOOP.x }; let mutable = { red: "#f00" }; mutable = other; const V = () => <><div style={{ color: LOOP.x }} /><div style={{ color: mutable.red }} /></>;', filename: COMPONENT },
    { name: "ignores test files", code: '<div style={{ width: 200 }} />', filename: "/repo/src/components/progress-bar.test.tsx" },
  ],
  invalid: [
    ...[
      'const BOX = { width: 200 }; const V = () => <div style={BOX} />;',
      'const V = () => <div style={BOX} />; const BOX: React.CSSProperties = { width: 200 };',
      'const BOX: CSSProperties = { width: 200 } as const; const V = () => <div style={BOX} />;',
      'const BOX = { width: 200 } satisfies CSSProperties; type Box = typeof BOX; const V = () => <div style={BOX} />;',
      'const V = () => { const box = { width: 200 }; return <div style={open ? box : undefined} />; };',
      'const BOX = { width: 200 }; const V = () => <div style={(open && BOX) as CSSProperties} />;',
    ].map((code) => ({
      name: `flags a static style object: ${code}`,
      code,
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" as const }],
    })),
    {
      name: "flags each use of a static constant at its attribute",
      code: "const BOX = { width: 200 }; const V = () => <><div style={BOX} /><p style={BOX} /></>;",
      filename: COMPONENT,
      errors: [
        { messageId: "staticInlineStyle", column: 52 },
        { messageId: "staticInlineStyle", column: 69 },
      ],
    },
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
    {
      name: "flags static local scalar const values",
      code: 'const IOS_BLUE = "var(--ios-blue)"; const STATUS_H = 54; const V = () => <span style={{ color: IOS_BLUE, marginTop: STATUS_H }} />;',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags template literal with static conditional or const interpolation",
      code: 'const ACCENT = "var(--accent)"; const V = ({ ok }) => <div style={{ border: `1px solid ${ok ? ACCENT : "var(--muted)"}` }} />;',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags static binary arithmetic over literals and constants",
      code: 'const DESIGN_H = 1080; const HEADER_H = 64; const V = () => <><div style={{ height: 7 * 22 + 30 }} /><div style={{ height: DESIGN_H - HEADER_H }} /></>;',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }, { messageId: "staticInlineStyle" }],
    },
    {
      name: "flags static member accesses on local const objects including quoted static keys",
      code: 'const COLORS = { red: "#ff0000", "bg-red": "#cc0000" } as const; const V = () => <div style={{ color: COLORS.red, backgroundColor: COLORS["bg-red"] }} />;',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags nested static object member accesses with type assertions",
      code: 'const PALETTE = { red: "#ff0000" } satisfies Record<string, string>; const THEME = { colors: { primary: "#111" } as const, palette: PALETTE } as const; const V = () => <div style={{ color: THEME.colors.primary, borderColor: THEME.palette.red }} />;',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags static numeric member accesses in arithmetic and unary negation",
      code: 'const SIZES = { base: 8, gap: 4 } as const; const V = () => <div style={{ padding: SIZES.base * 2, marginTop: SIZES.base + SIZES.gap, marginLeft: -SIZES.base }} />;',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags static member access when a later key overrides earlier spread or dynamic key and object is only read",
      code: 'const COLORS = { ...defaults, red: dynamicColor, red: "#ff0000" }; const keys = Object.keys(COLORS); const V = () => <div style={{ color: COLORS.red }} />;',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }],
    },
    {
      name: "flags exported as-const primitive objects and flat primitive objects copied with Object.assign or spread",
      code: 'export const CHART = { in: "#1B7F4C", out: "#D93025" } as const; const FLAT = { red: "#ff0000", blue: "#0000ff" }; const copy = Object.assign({}, FLAT); const values = Object.values(FLAT); const clone = { ...FLAT }; const V = () => <><div style={{ background: CHART.in }} /><div style={{ color: FLAT.red }} /></>;',
      filename: COMPONENT,
      errors: [{ messageId: "staticInlineStyle" }, { messageId: "staticInlineStyle" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-static-inline-style"])).resolves.toBeGreaterThan(0);
});
