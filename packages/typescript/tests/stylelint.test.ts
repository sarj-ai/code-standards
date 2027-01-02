import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";
import stylelint from "stylelint";

const PACKAGE = fileURLToPath(new URL("../", import.meta.url));
const CONFIG = fileURLToPath(
  new URL("../../standards/src/sarj_standards/configs/stylelint.strict.json", import.meta.url),
);

async function warnings(code: string): Promise<readonly string[]> {
  const report = await stylelint.lint({ code, configFile: CONFIG, configBasedir: PACKAGE });
  return report.results.flatMap((result) => result.warnings.map((warning) => warning.rule));
}

describe("managed CSS guidance", () => {
  it.each([
    ["timeline reset", ".a { animation-timeline: scroll(); animation: reveal linear both; }"],
    ["escaped timeline", ".a { animation-\\74imeline: scroll(); animation: reveal 1s; }"],
    [
      "escaped transition",
      ".a { transition-behavior: allow-discrete; tran\\73ition: display 1s; }",
    ],
    ["mixed timeline list", ".a { animation-timeline: auto, scroll(); animation: reveal 1s; }"],
    [
      "partially reset behaviors",
      ".a { transition-behavior: allow-discrete, allow-discrete; transition: display 1s allow-discrete, visibility 1s; }",
    ],
    [
      "repeating discrete behavior",
      ".a { transition-behavior: allow-discrete; transition: display 1s allow-discrete, visibility 1s; }",
    ],
    ["range reset", ".a { animation-range: entry 0% cover 50%; animation: reveal linear both; }"],
    [
      "discrete behavior reset",
      ".a { transition-behavior: allow-discrete; transition: display 1s; }",
    ],
  ])("reports %s", async (_label, css) => {
    expect(await warnings(css)).toContain("@sarj/no-modern-shorthand-reset");
  });

  it.each([
    ["timeline restored", ".a { animation: reveal linear both; animation-timeline: scroll(); }"],
    [
      "escaped restoration",
      ".a { animation-timeline: scroll(); animation: reveal 1s; animation-\\74imeline: view(); }",
    ],
    ["initial range with spaces", ".a { animation-range: normal   normal; animation: reveal 1s; }"],
    [
      "initial range with a comment",
      ".a { animation-range: normal\t/* start */ normal; animation: reveal 1s; }",
    ],
    ["initial timeline list", ".a { animation-timeline: auto, auto; animation: reveal 1s; }"],
    [
      "initial behavior list",
      ".a { transition-behavior: normal, normal; transition: display 1s; }",
    ],
    [
      "restored behavior by index",
      ".a { transition-behavior: normal, allow-discrete; transition: opacity 1s, display 1s allow-discrete; }",
    ],
    [
      "unused discrete behavior",
      ".a { transition-behavior: normal, allow-discrete; transition: opacity 1s; }",
    ],
    [
      "range restored as longhands",
      ".a { animation-range: entry; animation: reveal 1s; animation-range-start: entry 0%; animation-range-end: exit 100%; }",
    ],
    ["rule revert", ".a { animation-timeline: scroll(); animation: revert-rule; }"],
    ["inherited timeline", ".a { animation-timeline: INHERIT; animation: reveal 1s; }"],
    ["escaped inherited timeline", ".a { animation-timeline: \\69nherit; animation: reveal 1s; }"],
    [
      "variable shorthand",
      ".a { transition-behavior: allow-discrete; transition: var(--transition); }",
    ],
    [
      "escaped variable shorthand",
      ".a { transition-behavior: allow-discrete; transition: v\\61r(--transition); }",
    ],
    [
      "escaped environment shorthand",
      ".a { animation-timeline: scroll(); animation: e\\6ev(--animation); }",
    ],
    ["initial timeline", ".a { animation-timeline: auto; animation: reveal 1s; }"],
    ["escaped initial timeline", ".a { animation-timeline: \\61uto; animation: reveal 1s; }"],
    ["disabled animation", ".a { animation-timeline: scroll(); animation: none; }"],
    ["escaped disabled animation", ".a { animation-timeline: scroll(); animation: \\6eone; }"],
    [
      "explicit discrete shorthand",
      ".a { transition-behavior: allow-discrete; transition: display 1s allow-discrete; }",
    ],
    [
      "escaped discrete shorthand",
      ".a { transition-behavior: allow-discrete; transition: display 1s allow-\\64iscrete; }",
    ],
    ["separate cascade", ".a { animation-timeline: scroll(); } .b { animation: reveal 1s; }"],
    [
      "Tailwind media tokens",
      "@utility container { @media (width >= --theme(--breakpoint-sm)) { max-width: none; } }",
    ],
    ["mixed typography", ".a { font-size: clamp(1rem, 1rem + 1vw, 2rem); }"],
    ["mixed calculation", ".a { font-size: calc(1rem + 2px); }"],
    ["zero and relative text", ".a { font-size: 0; } .b { font-size: 120%; }"],
    [
      "Tailwind syntax",
      '@import "tailwindcss"; @theme { --color-brand: #123456; } .a { @apply flex; color: var(--color-brand); }',
    ],
    [
      "modern CSS",
      ".a { display: grid; grid-template-columns: subgrid; text-wrap: balance; interpolate-size: allow-keywords; & > p { color: light-dark(var(--ink), var(--paper)); } }",
    ],
    [
      "logical properties and modern viewport/transitions",
      ".a { margin-inline-start: 1rem; padding-inline-end: 0.5rem; inset-inline-end: 0; height: 100dvh; transition: opacity 0.2s ease, transform 0.2s ease; }",
    ],
    [
      "safe outline replacement with box-shadow",
      ".btn:focus { outline: none; box-shadow: 0 0 0 2px var(--ring); }",
    ],
    [
      "safe outline suppression paired with focus-visible rule",
      ".btn:focus { outline: none; } .btn:focus-visible { outline: 2px solid var(--ring); }",
    ],
    ["safe mouse-only focus suppression", ".btn:focus:not(:focus-visible) { outline: none; }"],
    [
      "outline drawn by the container that has focus",
      ".group:has(:focus-visible) { outline: 2px solid var(--ring); } .group :focus-visible { outline: none; }",
    ],
    [
      "border drawn by a focus-within container",
      ".group:focus-within { border-color: var(--ring); } .group input { border: 0; outline: 0; }",
    ],
    [
      "focus-within mark on the focused element itself",
      ".menu { outline: none; } .menu:focus-within { box-shadow: 0 0 0 2px var(--ring); }",
    ],
    [
      "outline drawn by a container that names the focused element",
      ".card:has(.link:focus-visible) { outline: 2px solid var(--ring); } .link:focus-visible { outline: none; }",
    ],
    [
      "focus mark drawn by a descendant",
      ".btn:focus-visible { outline: none; } .btn:focus-visible .disc { box-shadow: 0 0 0 2px var(--ring); }",
    ],
    [
      "focus mark drawn by a pseudo-element",
      ".btn:focus-visible { outline: none; } .btn:focus-visible::after { outline: 2px solid var(--ring); }",
    ],
    [
      "logical border colour on focus",
      ".amount:focus { outline: none; border-block-end-color: var(--ring); }",
    ],
    [
      "base suppression with a mark on focus",
      ".field input { outline: none; border: 1px solid var(--line); } input:focus { border-color: var(--ring); }",
    ],
    [
      "nested focus-visible rule",
      ".btn { outline: none; &:focus-visible { outline: 2px solid var(--ring); } }",
    ],
    [
      "focus-visible rule over a selector list",
      ":is(.a, .b) { outline: none; } :is(.a, .b):focus-visible { outline: 2px solid var(--ring); }",
    ],
    [
      "highlighted menu item",
      '[role="menuitem"][data-highlighted] { outline: none; background-color: var(--accent); }',
    ],
    [
      "focus inside a selector list",
      ":is(input:focus, textarea:focus) { outline: none; box-shadow: 0 0 0 2px var(--ring); }",
    ],
    [
      "selector list matched one alternative at a time",
      ".a, .b { outline: none; } :is(.a, .b):focus-visible { outline: 2px solid var(--ring); }",
    ],
    [
      "focused shadow host",
      ":host(:focus) { outline: none; } :host(:focus-visible) { outline: 2px solid var(--ring); }",
    ],
    [
      "shadow reset on focus and drawn on focus-visible",
      ".btn:focus { outline: none; box-shadow: none; } .btn:focus-visible { box-shadow: 0 0 0 2px var(--ring); }",
    ],
    [
      "keyframes guarded by prefers-reduced-motion",
      "@keyframes pulse { from { opacity: 0.5; } to { opacity: 1; } } @media (prefers-reduced-motion: reduce) { .dot { animation: none; } }",
    ],
    [
      "modern color and media query syntax",
      "@media (width >= 48rem) { .a { --accent: hsl(180deg 50% 50% / 50%); } }",
    ],
  ])("preserves %s", async (_label, css) => {
    expect(await warnings(css)).toEqual([]);
  });

  it("preserves range restored against shorthand reset", async () => {
    expect(
      await warnings(
        ".a { animation-range: entry; animation: reveal linear both; animation-range: exit; }",
      ),
    ).not.toContain("@sarj/no-modern-shorthand-reset");
  });

  it("preserves important longhand against shorthand reset", async () => {
    expect(
      await warnings(".a { animation-timeline: scroll() !important; animation: reveal 1s; }"),
    ).not.toContain("@sarj/no-modern-shorthand-reset");
  });

  it("preserves zero pixel font-size against disallowed font-size list", async () => {
    expect(await warnings(".a { font-size: 0px; }")).not.toContain(
      "declaration-property-value-disallowed-list",
    );
  });

  it("ignores an invalid transition behavior", async () => {
    expect(
      await warnings(".a { transition-behavior: sometimes; transition: display 1s; }"),
    ).not.toContain("@sarj/no-modern-shorthand-reset");
  });

  it.each([
    ["declaration-property-value-disallowed-list", ".a { font-size: 16px; }"],
    ["declaration-property-value-disallowed-list", ".a { transition: all 0.2s ease; }"],
    ["declaration-property-value-disallowed-list", ".a { height: 100vh; }"],
    ["declaration-property-value-disallowed-list", ".a { min-height: calc(100vh - 32px); }"],
    ["declaration-property-value-disallowed-list", ".a { block-size: 100vh; }"],
    ["declaration-property-value-disallowed-list", ".a { min-block-size: 100vh; }"],
    ["declaration-property-value-disallowed-list", ".a { transition-property: all; }"],
    [
      "declaration-block-no-shorthand-property-overrides",
      ".a { animation-duration: 2s; animation: reveal 1s; }",
    ],
    ["declaration-block-no-duplicate-properties", ".a { color: red; color: blue; }"],
    ["declaration-no-important", ".a { width: 10rem !important; }"],
    ["color-function-notation", ".a { color: rgb(0, 0, 0); }"],
    ["alpha-value-notation", ".a { color: rgb(0 0 0 / 0.5); }"],
    ["hue-degree-notation", ".a { color: hsl(180 50% 50%); }"],
    ["no-duplicate-selectors", ".a { color: red; } .a { background: blue; }"],
    ["length-zero-no-unit", ".a { margin-block-start: 0px; }"],
    ["property-disallowed-list", ".a { margin-left: 1rem; }"],
    ["property-disallowed-list", ".a { right: 1rem; }"],
    ["property-disallowed-list", ".a { border-left-width: 1px; }"],
    ["keyframe-declaration-no-important", "@keyframes reveal { to { opacity: 1 !important; } }"],
    ["named-grid-areas-no-invalid", '.a { grid-template-areas: "a a" "a b"; }'],
    ["media-query-no-invalid", "@media (min-width >= 30rem) { .a { color: red; } }"],
    ["custom-property-no-missing-var-function", ".a { --brand: red; color: --brand; }"],
    ["@sarj/no-unsafe-outline-none", ".btn:focus { outline: none; }"],
    ["@sarj/no-unsafe-outline-none", ".btn { outline: 0; }"],
    ["@sarj/no-unsafe-outline-none", ".btn { outline: 0 none; }"],
    ["@sarj/no-unsafe-outline-none", ".btn { outline-width: 0rem; }"],
    ["@sarj/no-unsafe-outline-none", ".btn { outline: none; border: 1px solid var(--line); }"],
    [
      "@sarj/no-unsafe-outline-none",
      ".btn { outline: none; } .btn:focus-visible { cursor: pointer; }",
    ],
    [
      "@sarj/no-unsafe-outline-none",
      ".btn { outline: none; } .btn:focus-visible { outline: 2px solid transparent; }",
    ],
    [
      "@sarj/no-unsafe-outline-none",
      ".btn:focus { outline: none; } .btn:focus:not(:focus-visible) { box-shadow: 0 0 0 2px var(--ring); }",
    ],
    ["@sarj/no-unsafe-outline-none", ".a:focus:not(:focus-visible), .b:focus { outline: none; }"],
    [
      "@sarj/no-unsafe-outline-none",
      ".group:focus-within { border-color: var(--ring); } .other input { outline: none; }",
    ],
    [
      "@sarj/no-unsafe-outline-none",
      ".group:has(input:focus-visible) { border-color: var(--ring); } input { outline: none; }",
    ],
    [
      "@sarj/no-unsafe-outline-none",
      ".group:focus-within { opacity: 1; } .group input { outline: none; }",
    ],
    [
      "@sarj/no-unsafe-outline-none",
      ".group:focus-within { border-color: var(--ring); } .group + input { outline: none; }",
    ],
    [
      "@sarj/no-unsafe-outline-none",
      ":focus-visible { outline: 2px solid var(--ring); } .btn:focus-visible { outline: none; }",
    ],
    [
      "@sarj/no-unsafe-outline-none",
      ":focus-visible { outline: 2px solid var(--ring); --offset: 4px; } .btn:focus-visible { outline: none; }",
    ],
    [
      "@sarj/no-unsafe-outline-none",
      ":focus-visible { box-shadow: 0 0 0 2px var(--ring); } .btn:focus-visible { outline: none; box-shadow: none; }",
    ],
    [
      "@sarj/no-unsafe-outline-none",
      ".btn:focus { box-shadow: 0 0 0 2px var(--ring); } .btn.flat:focus { outline: none; box-shadow: none; }",
    ],
    [
      "@sarj/no-unsafe-outline-none",
      ".field input { outline: none; } .field > input:focus { border-color: var(--ring); }",
    ],
    [
      "@sarj/no-unsafe-outline-none",
      ".btn { outline: none; } .btn:focus::placeholder { background: var(--ring); }",
    ],
    [
      "@sarj/require-reduced-motion-guard",
      "@keyframes spin { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }",
    ],
    ["@sarj/require-reduced-motion-guard", ".loader { animation: spin 1s linear infinite; }"],
    ["@sarj/require-reduced-motion-guard", ".loader { animation-iteration-count: infinite; }"],
    ["@sarj/require-reduced-motion-guard", ".loader { animation-iteration-count: 1, infinite; }"],
    ["@sarj/require-reduced-motion-guard", "html { scroll-behavior: smooth; }"],
    [
      "@sarj/require-reduced-motion-guard",
      "html { scroll-behavior: smooth; } @media (prefers-reduced-motion: reduce) { * { animation: none; } }",
    ],
  ])("uses rule %s for %s", async (id, css) => {
    expect(await warnings(css)).toContain(id);
  });

  it("accepts scroll-behavior: smooth when guarded by prefers-reduced-motion", async () => {
    expect(
      await warnings(
        "html { scroll-behavior: smooth; } @media (prefers-reduced-motion: reduce) { html { scroll-behavior: auto; } }",
      ),
    ).not.toContain("@sarj/require-reduced-motion-guard");
    expect(
      await warnings(
        "@media (prefers-reduced-motion: no-preference) { html { scroll-behavior: smooth; } }",
      ),
    ).not.toContain("@sarj/require-reduced-motion-guard");
    expect(await warnings("html { scroll-behavior: auto; }")).not.toContain(
      "@sarj/require-reduced-motion-guard",
    );
  });

  it("blocks prefixed media ranges and fixes them to inclusive comparisons", async () => {
    const code = `@media (min-width: 48rem) and (max-width: 64rem) { .a { display: block; } }
@media (max-width: 25rem), (max-height: 30rem) { .a { display: block; } }
@media (width <= 48rem) and (prefers-reduced-motion: reduce) { .a { display: block; } }`;
    const options = { code, configFile: CONFIG, configBasedir: PACKAGE };
    const report = await stylelint.lint(options);
    const expected = { rule: "media-feature-range-notation", severity: "error" };
    expect(report.errored).toBe(true);
    expect(report.results.flatMap((result) => result.warnings)).toMatchObject([
      { rule: "@sarj/prefer-media-query-range", severity: "warning", line: 1 },
      { ...expected, line: 1 },
      { ...expected, line: 1 },
      { ...expected, line: 2 },
      { ...expected, line: 2 },
    ]);

    const fixed = await stylelint.lint({ ...options, fix: true });
    expect(fixed).toMatchObject({
      errored: false,
      code: `@media (48rem <= width <= 64rem) { .a { display: block; } }
@media (width <= 25rem), (height <= 30rem) { .a { display: block; } }
@media (width <= 48rem) and (prefers-reduced-motion: reduce) { .a { display: block; } }`,
    });
  });

  it("blocks ID selectors and accepts class and data-attribute selectors", async () => {
    const report = await stylelint.lint({
      code: `#hero img { display: block; }
:is(#hero, .hero) img { display: block; }
[data-layout-item="hero"] img { display: block; }
.hero img { display: block; }`,
      configFile: CONFIG,
      configBasedir: PACKAGE,
    });
    expect(report.errored).toBe(true);
    expect(report.results.flatMap((result) => result.warnings)).toMatchObject([
      { rule: "selector-max-id", severity: "error", line: 1 },
      { rule: "selector-max-id", severity: "error", line: 2 },
    ]);
  });
});

describe("@sarj/no-literal-color-outside-token", () => {
  const RULE = "@sarj/no-literal-color-outside-token";
  async function count(css: string): Promise<number> {
    return (await warnings(css)).filter((rule) => rule === RULE).length;
  }

  it.each([
    ["hex", ".a { color: #fff; }", 1],
    ["invalid hex left to color-no-invalid-hex", ".a { color: #12; }", 0],
    ["named", ".a { background: white; }", 1],
    ["border image stops", ".a { border-image: linear-gradient(red, blue) 1; }", 2],
    ["list image stops", ".a { list-style-image: radial-gradient(red, blue); }", 2],
    ["generated image stops", ".a { content: repeating-linear-gradient(white, red 5px); }", 2],
    ["light-dark literals", ".a { color: light-dark(black, white); }", 2],
    ["two literals", ".a { border: 1px solid #334fae; background: #3b5bdb; }", 2],
    ["color function", ".a { box-shadow: 0 1px 2px rgb(0 0 0 / 5%); }", 1],
    [
      "literal mixed with a token",
      ".a { background: color-mix(in oklch, var(--primary) 85%, white); }",
      1,
    ],
    ["backdrop-filter named color", ".a { backdrop-filter: drop-shadow(0 2px 4px red); }", 1],
  ])("reports %s", async (_label, css, expected) => {
    expect(await count(css)).toBe(expected);
  });

  it.each([
    [
      "token definition",
      ":root { --brand: #392868; --tint: color-mix(in oklch, #392868 85%, white); }",
    ],
    [
      "token read",
      ".a { color: var(--foreground); background: oklch(from var(--primary) l c h); }",
    ],
    ["keywords", ".a { color: currentColor; background: transparent; border-color: inherit; }"],
    [
      "mask alpha",
      ".a { mask-image: linear-gradient(to bottom, #000 80%, transparent); -webkit-mask-image: radial-gradient(black 1px, transparent); }",
    ],
    ["strings and urls", '.a { content: "white #fff"; background-image: url("#red"); }'],
    ["non-color identifiers", ".a { animation-name: tan; grid-area: navy; }"],
    ["paint worklet name and arguments", ".a { background: paint(tan, red, #abc); }"],
    ["element reference", ".a { background-image: element(#abc); }"],
    ["registered token", '@property --brand { syntax: "<color>"; inherits: false; initial-value: #fff; }'],
    [
      "values the parser rejects",
      ".a { color: theme(colors.red.500); filter: progid:DXImageTransform.Microsoft.Alpha(opacity=50); }",
    ],
  ])("accepts %s", async (_label, css) => {
    expect(await count(css)).toBe(0);
  });

  async function fix(code: string, tokens: Record<string, string>) {
    return stylelint.lint({
      code,
      fix: true,
      configBasedir: PACKAGE,
      config: { plugins: ["@sarj/eslint-plugin/stylelint"], rules: { [RULE]: [true, { tokens }] } },
    });
  }

  it("locates repeated color functions exactly and leaves them alone without a mapping", async () => {
    const code = ".a { box-shadow: 0 1px rgb(1 2 3), 0 2px rgb(1 2 3); }";
    const report = await stylelint.lint({ code, fix: true, configFile: CONFIG, configBasedir: PACKAGE });
    expect(report.code).toBe(code);
    const spans = report.results.flatMap((result) => result.warnings.filter((w) => w.rule === RULE));
    expect(spans.map((w) => w.column).sort((a, b) => a - b)).toEqual([
      code.indexOf("rgb") + 1, code.lastIndexOf("rgb") + 1,
    ]);
  });

  it("replaces only mapped literals and preserves comments and repeated stops on a second pass", async () => {
    const code = ".a { background: linear-gradient(#fff, /* frost */ rgb(1 2 3), #fff, red); }";
    const tokens = { "#fff": "--paper", "rgb(1 2 3)": "--ink" };
    const first = await fix(code, tokens);
    const expected = ".a { background: linear-gradient(var(--paper), /* frost */ var(--ink), var(--paper), red); }";
    expect(first.code).toBe(expected);
    expect(first.results[0]?.warnings).toMatchObject([{ rule: RULE, severity: "error" }]);
    expect((await fix(expected, tokens)).code).toBe(expected);
  });

  it("keeps token definitions, fallbacks, disabled lines and adjacent units intact", async () => {
    const code = `:root { --paper: #fff; }
.a { color: var(--ink, #fff); box-shadow: 0 1px#fff; }
/* stylelint-disable-next-line ${RULE} */
.b { color: #fff; }`;
    const report = await fix(code, { "#fff": "--paper" });
    expect(report.code).toBe(code);
    expect(report.results[0]?.warnings).toMatchObject([{ rule: RULE, line: 2 }]);
  });

  it("preserves mapped references and context-dependent colors", async () => {
    const code = ".a { background: -moz-element(#abc), paint(icon, red); color: rgb(from currentColor r g b / 0.5); fill: attr(red); }";
    const report = await fix(code, {
      "#abc": "--brand",
      "rgb(from currentColor r g b / 0.5)": "--muted",
      red: "--alert",
    });
    expect(report.code).toBe(code);
    expect(report.results[0]?.warnings).toEqual([]);
  });

  it("fixes only literal origins inside dynamic colors", async () => {
    const code = ".a { color: rgb(from #fff r g b / var(--alpha)); border-color: rgb(from light-dark(red, blue) r g b); }";
    const report = await fix(code, { "#fff": "--paper", red: "--day", blue: "--night" });
    expect(report.code).toBe(
      ".a { color: rgb(from var(--paper) r g b / var(--alpha)); border-color: rgb(from light-dark(var(--day), var(--night)) r g b); }",
    );
  });

  it("leaves system colors to the browser even with an exact mapping", async () => {
    const color = "rgb(from CanvasText r g b / 0.5)";
    const code = `.a { color: ${color}; }`;
    const report = await fix(code, { [color]: "--muted" });
    expect(report.code).toBe(code);
    expect(report.results[0]?.warnings).toEqual([]);
  });

  it("maps nested gradient stops in an image on the first pass", async () => {
    const code = ".a { list-style-image: linear-gradient(light-dark(red, blue), color-mix(in srgb, white, var(--ink))); }";
    const report = await fix(code, { red: "--day", blue: "--night", white: "--paper" });
    expect(report.code).toBe(
      ".a { list-style-image: linear-gradient(light-dark(var(--day), var(--night)), color-mix(in srgb, var(--paper), var(--ink))); }",
    );
  });

  it("rejects a replacement that is not a custom property name", async () => {
    const report = await fix(".a { color: #fff; }", { "#fff": "--paper, red" });
    expect(report.results[0]?.invalidOptionWarnings).toHaveLength(1);
  });
});

describe("obsolete vendor properties", () => {
  const DEAD = "@sarj/no-dead-vendor-property";
  const PREFIX = "property-no-vendor-prefix";

  async function fix(code: string) {
    const report = await stylelint.lint({ code, fix: true, configFile: CONFIG, configBasedir: PACKAGE });
    return { code: report.code, rules: report.results.flatMap((result) => result.warnings.map((w) => w.rule)) };
  }

  it.each([
    ["Internet Explorer", ".a { -ms-overflow-style: none; scrollbar-width: none; }"],
    ["Presto", ".a { -o-object-fit: cover; object-fit: cover; }"],
    ["KHTML", ".a { -khtml-opacity: 0.5; opacity: 0.5; }"],
    ["old iOS scrolling", ".a { -webkit-overflow-scrolling: touch; overflow: auto; }"],
    ["upper case", ".a { -MS-Overflow-Style: none; scrollbar-width: none; }"],
    ["escaped", ".a { -m\\73-overflow-style: none; scrollbar-width: none; }"],
  ])("reports a property only %s read", async (_label, css) => {
    expect(await warnings(css)).toEqual([DEAD]);
  });

  it.each([
    ["background-clip", ".a { -webkit-background-clip: text; background-clip: text; }"],
    ["appearance", ".a { -webkit-appearance: none; }"],
    ["mask", ".a { -webkit-mask-image: none; mask-image: none; }"],
  ])("reports the prefix that every supported browser dropped from %s", async (_label, css) => {
    expect(await warnings(css)).toEqual([PREFIX]);
  });

  it.each([
    ["Safari selection", "-webkit-user-select: none"],
    ["Safari text sizing", "-webkit-text-size-adjust: 100%"],
    ["Safari decoration breaks", "-webkit-box-decoration-break: clone"],
    ["Safari 17 blur", "-webkit-backdrop-filter: blur(4px)"],
    ["Safari decoration shorthand", "-webkit-text-decoration: underline dotted"],
    ["different mask keywords", "-webkit-mask-composite: xor"],
    ["unitless perspective", "-webkit-perspective: 1000"],
    ["a Firefox name other engines ignore", "-moz-appearance: textfield"],
    ["no standard property", "-webkit-font-smoothing: antialiased"],
    ["a token that only looks prefixed", "--ms-gap: 4px"],
  ])("accepts %s", async (_label, declaration) => {
    const reported = await warnings(`.a { ${declaration}; }`);
    expect(reported.filter((rule) => rule === DEAD || rule === PREFIX)).toEqual([]);
  });

  it.each([
    [
      "deletes dead properties",
      ".a {\n  -ms-overflow-style: none;\n  scrollbar-width: none;\n}\n",
      ".a {\n  scrollbar-width: none;\n}\n",
    ],
    [
      "keeps one declaration of a prefixed pair",
      ".a {\n  -webkit-background-clip: text;\n  background-clip: text;\n}\n",
      ".a {\n  background-clip: text;\n}\n",
    ],
    [
      "keeps the later value of a conflicting pair",
      ".a {\n  appearance: auto;\n  -webkit-appearance: none;\n}\n",
      ".a {\n  appearance: none;\n}\n",
    ],
    ["renames a prefix without a standard twin", ".a { -webkit-appearance: none; }\n", ".a { appearance: none; }\n"],
  ])("%s and converges", async (_label, before, after) => {
    expect(await fix(before)).toEqual({ code: after, rules: [] });
    expect(await fix(after)).toEqual({ code: after, rules: [] });
  });

  it("leaves a block that would become empty to the author", async () => {
    const code = ".a { -ms-overflow-style: none; }\n";
    expect(await fix(code)).toEqual({ code, rules: [DEAD] });
  });
});

describe("one declaration where two say the same", () => {
  const AXIS = "@sarj/prefer-axis-shorthand";
  const ALIAS = "color-function-alias-notation";

  async function fix(code: string) {
    const report = await stylelint.lint({ code, fix: true, configFile: CONFIG, configBasedir: PACKAGE });
    return { code: report.code, rules: report.results.flatMap((result) => result.warnings.map((w) => w.rule)) };
  }

  it.each([
    ["equal ends", "padding-top: 0; padding-bottom: 0", "padding-block: 0"],
    ["different ends", "margin-top: 0; margin-bottom: 35px", "margin-block: 0 35px"],
    ["ends in reverse order", "margin-bottom: 35px; margin-top: 0", "margin-block: 0 35px"],
    ["positions", "top: auto; bottom: calc(100% + 6px)", "inset-block: auto calc(100% + 6px)"],
    ["equal borders", "border-top: 1px solid var(--line); border-bottom: 1px solid var(--line)", "border-block: 1px solid var(--line)"],
    ["both axes", "padding-block: 10px; padding-inline: 16px", "padding: 10px 16px"],
    ["equal axes", "padding-block: 16px; padding-inline: 16px", "padding: 16px"],
    ["three values", "padding-block: 27px 18px; padding-inline: 18px", "padding: 27px 18px 18px"],
    ["ends that complete a box", "top: 0; bottom: 0; inset-inline: 0", "inset: 0"],
    ["a missing property on both ends", "top: var(--gap); bottom: var(--gap)", "inset-block: var(--gap)"],
    ["unrelated declarations between", "top: 0; color: inherit; bottom: 0", "color: inherit; inset-block: 0"],
    ["an earlier reset", "margin: 0; margin-top: 1rem; margin-bottom: 2rem", "margin: 0; margin-block: 1rem 2rem"],
    ["a later side", "padding-block: 4px; padding-inline: 8px; padding-inline-end: 0", "padding: 4px 8px; padding-inline-end: 0"],
    ["important pairs", "margin-top: 0 !important; margin-bottom: 0 !important", "margin-block: 0 !important"],
    ["upper case", "PADDING-TOP: 0; padding-bottom: 0", "padding-block: 0"],
  ])("joins %s and converges", async (_label, before, after) => {
    const block = (body: string) => `.a { ${body}; }\n`;
    expect(await warnings(block(before))).toContain(AXIS);
    const fixed = await fix(block(before));
    expect(fixed.code).toBe(block(after));
    expect(fixed.rules).not.toContain(AXIS);
    expect(await fix(block(after))).toEqual(fixed);
  });

  it("reports different ends with a custom property but leaves the edit to the author", async () => {
    const code = ".a { top: var(--gap); bottom: 0; }\n";
    expect(await fix(code)).toEqual({ code, rules: [AXIS] });
  });

  it.each([
    ["one side", ".a { margin-top: 0; }"],
    ["inline sides that differ", ".a { padding-block: 4px; padding-inline: 6px 8px; }"],
    ["a property that may hold two values", ".a { padding-block: 4px; padding-inline: var(--pad); }"],
    ["borders that differ", ".a { border-top: 0; border-bottom: 1px solid; }"],
    ["a shorthand between", ".a { margin-top: 1px; margin: 0; margin-bottom: 2px; }"],
    ["a side between", ".a { padding-block: 1px; padding-inline-end: 3px; padding-inline: 2px; }"],
    ["a border color between", ".a { border-top: 1px solid; border-color: red; border-bottom: 1px solid; }"],
    ["a nested rule between", ".a { margin-top: 1px; @media (width >= 40rem) { color: inherit; } margin-bottom: 2px; }"],
    ["only one important side", ".a { margin-top: 0 !important; margin-bottom: 0; }"],
    ["a fallback value", ".a { top: 0; top: env(safe-area-inset-top); bottom: 0; }"],
    ["an inherited side", ".a { margin-top: inherit; margin-bottom: 0; }"],
    ["four sides, which upstream joins", ".a { top: 0; right: 0; bottom: 0; left: 0; }"],
    ["sides in different rules", ".a { margin-top: 0; } .b { margin-bottom: 0; }"],
    ["keyframes", "@keyframes a { from { top: 0; bottom: 0; } }"],
    ["page margins", "@page { margin-top: 1cm; margin-bottom: 1cm; }"],
    ["vertical text in the file", ".v { writing-mode: vertical-rl; } .a { margin-top: 0; margin-bottom: 0; }"],
    ["a comment inside a value", ".a { margin-top: 0 /* flush */; margin-bottom: 1px /* gap */ 2px; }"],
    ["invalid values", ".a { margin-top: 1px 2px; margin-bottom: 0; }"],
    ["custom properties", ".a { --margin-top: 0; --margin-bottom: 0; }"],
  ])("accepts %s", async (_label, css) => {
    expect(await warnings(css)).not.toContain(AXIS);
  });

  it("turns a legacy color into the modern function in one run", async () => {
    const before = ":root { --a: rgba(0, 0, 0, 0.5); --b: hsla(120deg, 50%, 50%, 0.2); }\n";
    const after = ":root { --a: rgb(0 0 0 / 50%); --b: hsl(120deg 50% 50% / 20%); }\n";
    expect(await warnings(before)).toContain(ALIAS);
    expect(await fix(before)).toEqual({ code: after, rules: [] });
    expect(await fix(after)).toEqual({ code: after, rules: [] });
  });
});

describe("managed CSS compatibility", () => {
  it.each([
    ["Tailwind plugin before an import", '@import "tailwindcss";\n@plugin "@tailwindcss/typography";\n@import "tw-animate-css";\n'],
    ["chained negation, which outranks one list", ".a:not(.b):not(.c) { color: inherit; }\n"],
  ])("accepts %s", async (_label, css) => {
    expect(await warnings(css)).toEqual([]);
  });

  it("still reports an import after a style rule", async () => {
    expect(await warnings('.a { color: inherit; }\n@import "late.css";\n')).toContain("no-invalid-position-at-import-rule");
  });
});

describe("flow-relative value keywords", () => {
  const LAYOUT_KEYWORDS = "value-keyword-layout-mappings";

  it.each([
    ["text-align: left", ".a { text-align: left; }"],
    ["text-align: right", ".a { text-align: right; }"],
    ["text-align-last: right", ".a { text-align-last: right; }"],
    ["float: left", ".a { float: left; }"],
    ["clear: right", ".a { clear: right; }"],
    ["resize: vertical", ".a { resize: vertical; }"],
    ["resize: horizontal", ".a { resize: horizontal; }"],
  ])("reports %s", async (_label, css) => {
    expect(await warnings(css)).toContain(LAYOUT_KEYWORDS);
  });

  it.each([
    ["logical text-align", ".a { text-align: start; } .b { text-align: end; } .c { text-align: center; }"],
    ["logical text-align-last", ".a { text-align-last: end; }"],
    ["logical float and clear", ".a { float: inline-start; clear: inline-end; }"],
    ["logical and neutral resize", ".a { resize: block; } .b { resize: inline; } .c { resize: none; }"],
    ["offset properties whose logical keywords lack cross-browser support", ".a { offset-anchor: left top; offset-position: right bottom; }"],
  ])("accepts %s", async (_label, css) => {
    expect(await warnings(css)).not.toContain(LAYOUT_KEYWORDS);
  });

  it("leaves direction-dependent fixes to the author", async () => {
    const code = '[dir="rtl"] { text-align: right; }\n';
    const report = await stylelint.lint({ code, fix: true, configFile: CONFIG, configBasedir: PACKAGE });
    expect(report.code).toBe(code);
    expect(report.results.flatMap((result) => result.warnings.map((w) => w.rule))).toEqual([LAYOUT_KEYWORDS]);
  });
});

describe("concise hex colors and safe CSS quoting", () => {
  const HEX = "color-hex-length";
  const URL_QUOTES = "function-url-quotes";
  const ATTR_QUOTES = "selector-attribute-quotes";

  async function fix(code: string) {
    const report = await stylelint.lint({ code, fix: true, configFile: CONFIG, configBasedir: PACKAGE });
    return { code: report.code, rules: report.results.flatMap((result) => result.warnings.map((w) => w.rule)) };
  }

  it.each([
    ["collapsible 6-digit hex", ":root { --paper: #ffffff; }", HEX],
    ["collapsible 8-digit hex", ":root { --scrim: #000000cc; }", HEX],
    ["unquoted url()", ".icon { background-image: url(/sprite.svg); }", URL_QUOTES],
    ["unquoted attribute selector value", ".panel[data-theme=dark] { color: inherit; }", ATTR_QUOTES],
  ])("reports %s", async (_label, css, expectedRule) => {
    expect(await warnings(css)).toContain(expectedRule);
  });

  it.each([
    ["short and non-collapsible hex", ":root { --paper: #fff; --brand: #392868; --scrim: #0008; }"],
    ["quoted url()", '.icon { background-image: url("/sprite.svg"); }'],
    ["quoted or valueless attribute selector", '.panel[data-theme="dark"][hidden] { color: inherit; }'],
  ])("accepts %s", async (_label, css) => {
    const found = await warnings(css);
    expect(found).not.toContain(HEX);
    expect(found).not.toContain(URL_QUOTES);
    expect(found).not.toContain(ATTR_QUOTES);
  });

  it("autofixes hex length, url quotes, and attribute quotes in one pass", async () => {
    const before =
      ":root { --paper: #ffffff; --scrim: #000000cc; }\n.card[data-theme=dark] { background-image: url(/bg.svg); }\n";
    const after =
      ':root { --paper: #fff; --scrim: #000c; }\n.card[data-theme="dark"] { background-image: url("/bg.svg"); }\n';
    expect(await fix(before)).toEqual({ code: after, rules: [] });
    expect(await fix(after)).toEqual({ code: after, rules: [] });
  });
});

describe("@sarj/prefer-media-query-range", () => {
  const RANGE = "@sarj/prefer-media-query-range";

  async function fix(code: string) {
    const report = await stylelint.lint({ code, fix: true, configFile: CONFIG, configBasedir: PACKAGE });
    return { code: report.code, rules: report.results.flatMap((result) => result.warnings.map((w) => w.rule)) };
  }

  it.each([
    [
      "legacy min-width and max-width",
      "@media (min-width: 768px) and (max-width: 1023px) { .a { display: block; } }\n",
      "@media (768px <= width <= 1023px) { .a { display: block; } }\n",
    ],
    [
      "range notation with strict upper bound",
      "@media (width >= 40rem) and (width < 64rem) { .a { display: block; } }\n",
      "@media (40rem <= width < 64rem) { .a { display: block; } }\n",
    ],
    [
      "reversed upper-then-lower bounds",
      "@media (width <= 64rem) and (width > 40rem) { .a { display: block; } }\n",
      "@media (40rem < width <= 64rem) { .a { display: block; } }\n",
    ],
    [
      "value-first bounds",
      "@media (40rem <= width) and (64rem > width) { .a { display: block; } }\n",
      "@media (40rem <= width < 64rem) { .a { display: block; } }\n",
    ],
    [
      "media type and extra condition preserved",
      "@media screen and (width >= 40rem) and (hover: hover) and (width <= 64rem) { .a { display: block; } }\n",
      "@media screen and (40rem <= width <= 64rem) and (hover: hover) { .a { display: block; } }\n",
    ],
    [
      "height bounds",
      "@media (height >= 30rem) and (height < 50rem) { .a { display: block; } }\n",
      "@media (30rem <= height < 50rem) { .a { display: block; } }\n",
    ],
    [
      "calc() values",
      "@media (width >= calc(40rem + 1px)) and (width <= 64rem) { .a { display: block; } }\n",
      "@media (calc(40rem + 1px) <= width <= 64rem) { .a { display: block; } }\n",
    ],
    [
      "comma-separated branches where only one collapses",
      "@media (max-height: 727px), (min-width: 640px) and (max-width: 1024px) { .a { display: block; } }\n",
      "@media (height <= 727px), (640px <= width <= 1024px) { .a { display: block; } }\n",
    ],
    [
      "two independent feature ranges in one query",
      "@media (width >= 40rem) and (width <= 64rem) and (height >= 20rem) and (height < 40rem) { .a { display: block; } }\n",
      "@media (40rem <= width <= 64rem) and (20rem <= height < 40rem) { .a { display: block; } }\n",
    ],
  ])("combines %s in one pass and converges", async (_label, before, after) => {
    expect(await warnings(before)).toContain(RANGE);
    const fixed = await fix(before);
    expect(fixed).toEqual({ code: after, rules: [] });
    expect(await fix(after)).toEqual(fixed);
  });

  it.each([
    ["already a two-sided range", "@media (40rem <= width < 64rem) { .a { display: block; } }"],
    ["single bound", "@media (width >= 40rem) { .a { display: block; } }"],
    ["different features", "@media (height <= 860px) and (width >= 1081px) { .a { display: block; } }"],
    ["or conjunction", "@media (width < 40rem) or (width >= 64rem) { .a { display: block; } }"],
    ["comma-separated bounds", "@media (width >= 40rem), (width <= 64rem) { .a { display: block; } }"],
    ["negated parenthesized condition", "@media (not (width >= 40rem)) and (width <= 64rem) { .a { display: block; } }"],
    ["two bounds in the same direction", "@media (width >= 40rem) and (width >= 50rem) { .a { display: block; } }"],
    ["three bounds on one feature", "@media (width >= 40rem) and (width >= 50rem) and (width <= 64rem) { .a { display: block; } }"],
    ["exact equality", "@media (width = 40rem) and (width <= 64rem) { .a { display: block; } }"],
    ["comments inside prelude", "@media (width >= 40rem) /* tablet */ and (width <= 64rem) { .a { display: block; } }"],
    ["non-range media features", "@media (prefers-reduced-motion: reduce) and (hover: hover) { .a { display: block; } }"],
  ])("accepts %s", async (_label, css) => {
    expect(await warnings(css)).not.toContain(RANGE);
  });
});

describe("@sarj/no-unlayered-tailwind-base", () => {
  const UNLAYERED = "@sarj/no-unlayered-tailwind-base";

  it.each([
    [
      "universal border-color reset after @import tailwindcss",
      '@import "tailwindcss";\n* { border-color: var(--line); }\n',
    ],
    [
      "universal box-sizing with pseudo-elements",
      '@import "tailwindcss";\n*, *::before, *::after { box-sizing: border-box; }\n',
    ],
    [
      "bare element margin/padding reset",
      '@import "tailwindcss" source(none);\np, h1, h2 { margin: 0; padding: 0; }\n',
    ],
    [
      "bare link color and decoration override",
      '@import "tailwindcss/utilities";\na { color: var(--brand); text-decoration: none; }\n',
    ],
    [
      "bare heading text-wrap override",
      '@import "tailwindcss";\nh1, h2, h3 { text-wrap: balance; }\n',
    ],
    [
      "bare list-style and image display resets",
      '@import "tailwindcss";\nul, ol { list-style: none; }\nimg { display: block; }\n',
    ],
    [
      "bare summary cursor override",
      '@import "tailwindcss";\nsummary { cursor: pointer; }\n',
    ],
    [
      "mixed selector list containing a bare element",
      '@import "tailwindcss";\n.prose a, a { color: var(--brand); }\n',
    ],
    [
      "url() tailwind import",
      '@import url("tailwindcss");\n* { border-color: var(--line); }\n',
    ],
  ])("reports %s", async (_label, css) => {
    expect(await warnings(css)).toContain(UNLAYERED);
  });

  it.each([
    [
      "universal and element rules wrapped in @layer base",
      '@import "tailwindcss";\n@layer base { * { border-color: var(--line); } a { text-decoration: none; } }\n',
    ],
    [
      "non-Tailwind stylesheet without @import tailwindcss",
      '* { box-sizing: border-box; }\na { color: var(--brand); text-decoration: none; }\n',
    ],
    [
      "Tailwind theme-only import without utilities",
      '@import "tailwindcss/theme";\n* { border-color: var(--line); }\n',
    ],
    [
      "html and body root shell defaults",
      '@import "tailwindcss";\nhtml, body { height: 100%; margin: 0; }\nbody { background: var(--bg); color: var(--fg); }\n',
    ],
    [
      "reduced-motion and print @media universal overrides",
      '@import "tailwindcss";\n@media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation-duration: 1ms; } }\n@media print { h1, h2 { break-after: avoid; } }\n',
    ],
    [
      "qualified selectors, pseudo-classes, pseudo-elements, and custom elements",
      '@import "tailwindcss";\n.card a { color: var(--brand); }\nbutton:not(:disabled) { cursor: pointer; }\n:focus-visible { outline: 2px solid var(--brand); }\n::selection { background: var(--accent); }\nnextjs-portal { display: none; }\n',
    ],
    [
      "non-utility properties and custom-property-only rules",
      '@import "tailwindcss";\ncode { font-feature-settings: "tnum"; }\nbutton { -webkit-tap-highlight-color: transparent; }\n* { --scope-gap: 1rem; }\n',
    ],
  ])("accepts %s", async (_label, css) => {
    expect(await warnings(css)).not.toContain(UNLAYERED);
  });
});

describe("@sarj/no-fixed-line-height", () => {
  const FIXED_LH = "@sarj/no-fixed-line-height";

  it.each([
    ["pixel line-height paired with rem font-size", ".card { font-size: 1rem; line-height: 20px; }"],
    ["decimal pixel line-height", ".label { font-size: 0.75rem; line-height: 15.5px; }"],
    ["uppercase pixel unit", ".copy { line-height: 24PX; }"],
    ["point line-height", ".print-copy { line-height: 14pt; }"],
    ["millimeter line-height", ".sheet { line-height: 6mm; }"],
    ["font shorthand with pixel line-height", ".title { font: 600 1rem/24px sans-serif; }"],
    ["font shorthand with var() font-size and pixel line-height", ".body { font: 400 var(--text-md)/22px sans-serif; }"],
    ["line-height differing from sibling height", ".row { height: 40px; line-height: 20px; }"],
  ])("reports %s", async (_label, css) => {
    expect(await warnings(css)).toContain(FIXED_LH);
  });

  it.each([
    ["unitless line-height", ".card { font-size: 1rem; line-height: 1.25; }"],
    ["integer unitless line-height", ".badge { line-height: 1; }"],
    ["zero line-height", ".icon { line-height: 0; }"],
    ["rem and em line-height", ".a { line-height: 1.5rem; } .b { line-height: 1.4em; }"],
    ["percentage and lh line-height", ".a { line-height: 150%; } .b { line-height: 1.2lh; }"],
    ["keyword line-height", ".a { line-height: normal; } .b { line-height: inherit; }"],
    ["var() and calc() line-height", ".a { line-height: var(--leading-body); } .b { line-height: calc(1em + 4px); }"],
    ["custom property containing line-height", ":root { --text-body--line-height: 20px; }"],
    ["font shorthand with unitless line-height", ".title { font: 600 1rem/1.5 sans-serif; }"],
    ["font shorthand without line-height", ".title { font: 600 1rem sans-serif; }"],
    ["single-line box matching sibling height", ".pin { height: 24px; line-height: 24px; }"],
    ["single-line box matching sibling block-size", ".pin { block-size: 24px; line-height: 24px; }"],
    ["font shorthand matching sibling height", ".chip { height: 24px; font: 500 0.75rem/24px sans-serif; }"],
  ])("accepts %s", async (_label, css) => {
    expect(await warnings(css)).not.toContain(FIXED_LH);
  });
});

describe("@sarj/no-fixed-font-size", () => {
  const FIXED_FS = "@sarj/no-fixed-font-size";

  it.each([
    ["font shorthand with pixel size and unitless line-height", ".body { font: 15px/1.5 sans-serif; }"],
    ["font shorthand with weight and pixel size", ".badge { font: 600 11px var(--f-body); }"],
    ["font shorthand with decimal pixel size", ".code { font: 12.5px/1.55 monospace; }"],
    ["font shorthand with uppercase pixel unit", ".copy { font: 16PX/1.4 sans-serif; }"],
    ["font shorthand with style, variant, weight, stretch, and pixel size", ".lead { font: italic small-caps 700 110% 18px/1.4 serif; }"],
    ["font shorthand with oblique angle and pixel size", ".note { font: oblique 12deg 14px/1.5 sans-serif; }"],
    ["multiline font shorthand with quoted family", '.user {\n  font:\n    500 16px "Brand",\n    sans-serif;\n}'],
    ["font shorthand with point size", ".legal { font: 10pt/1.4 serif; }"],
    ["font-size longhand with point unit", ".legal { font-size: 12pt; }"],
    ["font-size longhand with millimeter unit", ".sheet { font-size: 4mm; }"],
  ])("reports %s", async (_label, css) => {
    expect(await warnings(css)).toContain(FIXED_FS);
  });

  it.each([
    ["font shorthand with rem size and unitless line-height", ".body { font: 0.9375rem/1.5 var(--f-body); }"],
    ["font shorthand with weight and rem size", ".badge { font: 600 0.6875rem var(--f-body); }"],
    ["font shorthand with em and percentage sizes", ".a { font: 1.2em/1.4 sans-serif; } .b { font: 100%/1.5 sans-serif; }"],
    ["font shorthand with size keyword", ".a { font: 600 medium/1.5 sans-serif; }"],
    ["font shorthand with system font or CSS-wide keywords", ".a { font: inherit; } .b { font: caption; } .c { font: menu; }"],
    ["font shorthand with var() and clamp()", ".a { font: var(--body-font); } .b { font: 600 clamp(0.875rem, 1vw, 1rem)/1.4 sans-serif; }"],
    ["font shorthand with oblique angle and rem size", ".note { font: oblique 14deg 0.875rem/1.5 sans-serif; }"],
    ["font shorthand with relative size and fixed line-height (owned by no-fixed-line-height)", ".title { font: 600 1rem/24px sans-serif; }"],
    ["zero font shorthand size", ".icon { font: 0/0 sans-serif; } .zero { font: 0px sans-serif; }"],
    ["custom property containing font shorthand", ":root { --card-font: 600 14px/1.5 sans-serif; }"],
    ["print @page rule with physical units", "@page { font: 10pt/1.4 serif; font-size: 11pt; }"],
    ["font-size longhand with px (already reported by declaration-property-value-disallowed-list)", ".copy { font-size: 14px; }"],
  ])("accepts %s", async (_label, css) => {
    expect(await warnings(css)).not.toContain(FIXED_FS);
  });

  it("reports pixel font-size longhand once via declaration-property-value-disallowed-list without duplicating", async () => {
    const reported = await warnings(".copy { font-size: 14px; }");
    expect(reported).toContain("declaration-property-value-disallowed-list");
    expect(reported).not.toContain(FIXED_FS);
  });
});

describe("@sarj/no-layout-animation", () => {
  const LAYOUT_ANIM = "@sarj/no-layout-animation";

  it.each([
    ["top transition", ".sheet { transition: top 280ms ease-out; }"],
    ["left and top multi-layer transition", ".ring { transition: left 250ms ease, top 250ms ease; }"],
    ["logical inset-inline-start transition", ".thumb { transition: inset-inline-start 140ms ease; }"],
    ["inset shorthand transition", ".overlay { transition: inset 200ms ease; }"],
    ["padding shorthand transition", "body { transition: padding 200ms ease; }"],
    ["padding-inline-start transition", ".panel { transition: padding-inline-start 250ms ease-out; }"],
    ["margin-block-start transition", ".card { transition: margin-block-start 200ms ease; }"],
    ["transition mixing compositor and layout properties", ".pill { transition: opacity 200ms ease, left 300ms ease; }"],
    ["transition with var() duration", ".bar { transition: top var(--dur) ease; }"],
    ["transition-property with positioning property", ".pin { transition-property: inset-block-start; transition-duration: 200ms; }"],
    ["transition-property list including margin", ".box { transition-property: opacity, margin-top; transition-duration: 180ms; }"],
    ["@keyframes animating top", "@keyframes scan { 0% { top: 0%; } 100% { top: 100%; } }"],
    ["@keyframes animating inset-inline-start", "@keyframes slide { from { inset-inline-start: -40%; } to { inset-inline-start: 100%; } }"],
  ])("reports %s", async (_label, css) => {
    expect(await warnings(css)).toContain(LAYOUT_ANIM);
  });

  it.each([
    ["transform and opacity transitions", ".card { transition: transform 200ms ease, opacity 150ms ease; }"],
    ["individual translate and scale transitions", ".chip { transition: translate 200ms ease, scale 150ms ease; }"],
    ["color and shadow transitions", ".btn { transition: background-color 150ms ease, box-shadow 150ms ease; }"],
    ["transition: none", ".static { transition: none; }"],
    ["zero-second layout transition reset", ".instant { transition: top 0s, left 0ms; }"],
    ["transition-property paired with zero transition-duration", ".instant { transition-property: left, top; transition-duration: 0s; }"],
    ["custom property transition", ".orb { transition: --offset 250ms ease; }"],
    ["width and inline-size progress bar transitions", ".bar { transition: width 300ms ease; } .meter { transition: inline-size 250ms linear; }"],
    ["@keyframes animating transform and opacity", "@keyframes scan { from { transform: translateY(0); opacity: 1; } to { transform: translateY(100%); opacity: 0; } }"],
    ["@keyframes animating translate property", "@keyframes slide { from { translate: -40% 0; } to { translate: 100% 0; } }"],
    ["@keyframes collapsing height and padding", "@keyframes collapse { from { height: 4rem; padding-top: 0.75rem; } to { height: 0; padding-top: 0; margin: 0; } }"],
  ])("accepts %s", async (_label, css) => {
    expect(await warnings(css)).not.toContain(LAYOUT_ANIM);
  });

  it("reports each animated positioning property once per @keyframes block", async () => {
    const reported = await warnings(
      "@keyframes scan { 0% { top: 0%; } 50% { top: 50%; } 100% { top: 100%; } }\n@media (prefers-reduced-motion: reduce) { * { animation: none; } }",
    );
    expect(reported.filter((rule) => rule === LAYOUT_ANIM)).toHaveLength(1);
  });

  it("reports one diagnostic per multi-property transition declaration", async () => {
    const reported = await warnings(".ring { transition: left 250ms ease, top 250ms ease; }");
    expect(reported.filter((rule) => rule === LAYOUT_ANIM)).toHaveLength(1);
  });
});
