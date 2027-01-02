/** @fileoverview prefer-tailwind-var-syntax — the documentation and executable examples of `@sarj/prefer-tailwind-var-syntax`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_TAILWIND_VAR_SYNTAX_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Prefer Tailwind CSS v4 parenthesized custom property syntax over bracket var() notation.",
  rationale:
    "Tailwind CSS v4 introduced parenthesized shorthand for CSS custom properties (`bg-(--brand)`, `w-(--sidebar-width)`, `text-(length:--title-size)`), replacing the verbose v3 arbitrary-value form (`bg-[var(--brand)]`). Using the canonical v4 syntax removes boilerplate, matches the official Tailwind v4 upgrade codemod, and compiles to identical CSS declarations.",
  remediation:
    "Replace `prefix-[var(--name)]` with `prefix-(--name)` and typed `prefix-[type:var(--name)]` with `prefix-(type:--name)` (safe autofix). Keep bracket syntax when `var()` includes a fallback value (`bg-[var(--brand,#fff)]`) or is wrapped in a CSS function such as `calc()`.",
  category: "style",
  requiresTypeInformation: false,
  autofix: "safe",
  limitations: [
    "Activates only when the nearest `package.json` declares `tailwindcss` `4.x` or newer, leaving Tailwind v3 projects untouched.",
    "Rewrites single-argument `var(--custom-property)` utility tokens (with optional variants, negative prefixes, opacity modifiers, and Tailwind v4 data-type hints). Leaves fallback expressions (`var(--a, #fff)`), CSS functions (`calc(var(--a) + 1rem)`), arbitrary properties (`[color:var(--ink)]`), and glued template interpolations untouched.",
    "Inspects static class fragments in JSX `className` attributes and `cn` / `clsx` / `cva` / `tv` / `cx` / `twMerge` / `classNames` calls. Tests, stories, and generated files are excluded.",
  ],
  references: [
    "https://tailwindcss.com/docs/upgrade-guide#css-variable-shorthand",
    "https://tailwindcss.com/docs/adding-custom-styles#using-arbitrary-values",
  ],
  examples: [
    {
      id: "uses-tailwind-v4-var-shorthand",
      scenarioId: "tailwind-v4-var-syntax",
      title: "Use Tailwind v4 parenthesized custom property shorthand",
      outcome: "no-match",
      files: [
        {
          path: "package.json",
          source: '{\n  "dependencies": {\n    "tailwindcss": "^4.1.0"\n  }\n}\n',
        },
        {
          path: "src/card.tsx",
          source:
            'export function Card() {\n  return <div className="bg-(--surface) text-(--ink) border-(--line)/80 hover:bg-(--surface-hover)" />;\n}\n',
        },
      ],
      focusPath: "src/card.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "reports-bracket-var-in-tailwind-v4",
      scenarioId: "tailwind-v4-var-syntax",
      title: "Report verbose bracket var() syntax in Tailwind v4",
      outcome: "match",
      files: [
        {
          path: "package.json",
          source: '{\n  "dependencies": {\n    "tailwindcss": "^4.1.0"\n  }\n}\n',
        },
        {
          path: "src/card.tsx",
          source:
            'export function Card() {\n  return <div className="bg-[var(--surface)] text-[var(--ink)] border-[var(--line)]/80" />;\n}\n',
        },
      ],
      focusPath: "src/card.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "uses-typed-tailwind-v4-var-shorthand",
      scenarioId: "tailwind-v4-typed-var",
      title: "Use Tailwind v4 typed parenthesized custom property syntax",
      outcome: "no-match",
      files: [
        {
          path: "package.json",
          source: '{\n  "dependencies": {\n    "tailwindcss": "^4.1.0"\n  }\n}\n',
        },
        {
          path: "src/heading.tsx",
          source:
            'export function Heading() {\n  return <h2 className="text-(length:--title-size) border-(color:--line)" />;\n}\n',
        },
      ],
      focusPath: "src/heading.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "reports-typed-bracket-var-in-tailwind-v4",
      scenarioId: "tailwind-v4-typed-var",
      title: "Report typed bracket var() syntax in Tailwind v4",
      outcome: "match",
      files: [
        {
          path: "package.json",
          source: '{\n  "dependencies": {\n    "tailwindcss": "^4.1.0"\n  }\n}\n',
        },
        {
          path: "src/heading.tsx",
          source:
            'export function Heading() {\n  return <h2 className="text-[length:var(--title-size)] border-[color:var(--line)]" />;\n}\n',
        },
      ],
      focusPath: "src/heading.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "preserves-var-with-fallback",
      title: "Keep bracket syntax when var() provides a fallback value",
      outcome: "no-match",
      files: [
        {
          path: "package.json",
          source: '{\n  "dependencies": {\n    "tailwindcss": "^4.1.0"\n  }\n}\n',
        },
        {
          path: "src/panel.tsx",
          source:
            'export function Panel() {\n  return <div className="bg-[var(--surface,#fff)] w-[calc(var(--sidebar-w)+1rem)]" />;\n}\n',
        },
      ],
      focusPath: "src/panel.tsx",
      expectedCount: 0,
      public: false,
    },
    {
      id: "ignores-tailwind-v3-projects",
      title: "Skip bracket var() syntax on Tailwind v3 projects",
      outcome: "no-match",
      files: [
        {
          path: "package.json",
          source: '{\n  "dependencies": {\n    "tailwindcss": "^3.4.17"\n  }\n}\n',
        },
        {
          path: "src/legacy-card.tsx",
          source:
            'export function LegacyCard() {\n  return <div className="bg-[var(--surface)] text-[var(--ink)]" />;\n}\n',
        },
      ],
      focusPath: "src/legacy-card.tsx",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
