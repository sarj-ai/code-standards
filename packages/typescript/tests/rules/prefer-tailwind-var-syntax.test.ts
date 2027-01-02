import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-tailwind-var-syntax.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const TEMP_ROOT = mkdtempSync(join(tmpdir(), "sarj-tw-var-"));
const V4_DIR = join(TEMP_ROOT, "v4");
const V3_DIR = join(TEMP_ROOT, "v3");
const NO_TW_DIR = join(TEMP_ROOT, "no-tw");

mkdirSync(V4_DIR, { recursive: true });
mkdirSync(V3_DIR, { recursive: true });
mkdirSync(NO_TW_DIR, { recursive: true });
writeFileSync(join(V4_DIR, "package.json"), JSON.stringify({ dependencies: { tailwindcss: "^4" } }));
writeFileSync(join(V3_DIR, "package.json"), JSON.stringify({ dependencies: { tailwindcss: "^3.4.17" } }));
writeFileSync(join(NO_TW_DIR, "package.json"), JSON.stringify({ dependencies: {} }));

const V4_FILE = join(V4_DIR, "card.tsx");
const V3_FILE = join(V3_DIR, "card.tsx");
const NO_TW_FILE = join(NO_TW_DIR, "card.tsx");

afterAll(() => {
  rmSync(TEMP_ROOT, { recursive: true, force: true });
});

ruleTester({ lang: "tsx" }).run("prefer-tailwind-var-syntax", rule, {
  valid: [
    {
      name: "accepts canonical Tailwind v4 parenthesized custom property syntax",
      filename: V4_FILE,
      code: '<div className="bg-(--surface) text-(--ink) border-(--line)/80 -mt-(--spacing)" />',
    },
    {
      name: "skips Tailwind v3 projects",
      filename: V3_FILE,
      code: '<div className="bg-[var(--surface)] text-[var(--ink)] max-h-[--menu-max-h]" />',
    },
    {
      name: "skips projects without tailwindcss declared",
      filename: NO_TW_FILE,
      code: '<div className="bg-[var(--surface)]" />',
    },
    {
      name: "preserves var() with fallback values",
      filename: V4_FILE,
      code: '<div className="bg-[var(--surface,#fff)] text-[var(--ink, black)]" />',
    },
    {
      name: "preserves CSS functions wrapping var()",
      filename: V4_FILE,
      code: '<div className="w-[calc(var(--sidebar-w)+1rem)] bg-[url(var(--hero-img))]" />',
    },
    {
      name: "preserves arbitrary CSS property declarations",
      filename: V4_FILE,
      code: '<div className="[--panel-bg:var(--surface)] [color:var(--ink)]" />',
    },
    {
      name: "skips glued template interpolations",
      filename: V4_FILE,
      code: '<div className={`bg-[var(--${token})]`} />',
    },
    {
      name: "preserves literal dashed-ident utilities such as transition-[--accent]",
      filename: V4_FILE,
      code: '<div className="transition-[--accent] will-change-[--progress]" />',
    },
  ],
  invalid: [
    {
      name: "rewrites basic bracket var() utilities to parenthesized syntax",
      filename: V4_FILE,
      code: '<div className="bg-[var(--surface)] text-[var(--ink)] border-[var(--line)]" />',
      output: '<div className="bg-(--surface) text-(--ink) border-(--line)" />',
      errors: [{ messageId: "preferVarSyntax" }],
    },
    {
      name: "preserves variants, opacity modifiers, negative prefix, and arbitrary variants",
      filename: V4_FILE,
      code: '<div className="hover:from-[var(--brand)] bg-[var(--bg)]/50 -mt-[var(--gap)] [&_svg]:fill-[var(--icon)]" />',
      output: '<div className="hover:from-(--brand) bg-(--bg)/50 -mt-(--gap) [&_svg]:fill-(--icon)" />',
      errors: [{ messageId: "preferVarSyntax" }],
    },
    {
      name: "rewrites typed bracket var() hints to v4 typed shorthand",
      filename: V4_FILE,
      code: '<div className="text-[length:var(--title-size)] border-[color:var(--line)]" />',
      output: '<div className="text-(length:--title-size) border-(color:--line)" />',
      errors: [{ messageId: "preferVarSyntax" }],
    },
    {
      name: "rewrites inside cn() and template literals while keeping fallback intact",
      filename: V4_FILE,
      code: 'const cls = cn("ring-[var(--ring)]", `p-[var(--pad)] ${extra}`, "bg-[var(--a,#000)]");',
      output: 'const cls = cn("ring-(--ring)", `p-(--pad) ${extra}`, "bg-[var(--a,#000)]");',
      errors: [{ messageId: "preferVarSyntax" }, { messageId: "preferVarSyntax" }],
    },
    {
      name: "rewrites removed Tailwind v3 bracket custom-property shorthand in v4 projects",
      filename: V4_FILE,
      code: '<div className="max-h-[--menu-max-h] origin-[--menu-origin] text-[length:--title-size] hover:bg-[--surface]/80" />',
      output: '<div className="max-h-(--menu-max-h) origin-(--menu-origin) text-(length:--title-size) hover:bg-(--surface)/80" />',
      errors: [{ messageId: "preferVarSyntax" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-tailwind-var-syntax"])).resolves.toBeGreaterThan(0);
});
