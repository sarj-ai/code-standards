/** @fileoverview no-arbitrary-tailwind-values — the documentation and executable examples of `@sarj/no-arbitrary-tailwind-values`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_ARBITRARY_TAILWIND_VALUES_DOCUMENTATION = {
  defaultLevel: "error",
  requiresTypeInformation: false,
  autofix: "safe",
  summary: "Disallow unscaled arbitrary bracket Tailwind utility values outside design tokens.",
  rationale: "Arbitrary pixel and magic values bypass the spacing, typography, and radius scales and cause visual drift.",
  remediation: "Replace arbitrary bracket values with standard Tailwind scale utilities or CSS custom-property tokens (`var(--...)`).",
  category: "maintainability",
  limitations: [
    "Allows CSS custom-property tokens (`var(--...)`), `env(...)`, `url(...)`, variant selectors (`data-[...]:`, `aria-[...]:`, `[&_svg]:`), and configured `allowedPrefixes` (default `grid-cols-`, `grid-rows-`). Design-system primitives under `components/ui/**` and `design-system/**`, tests, stories, and generated files are excluded.",
    "Allows explicit transition properties such as `transition-[width,height]`. Checks transition durations, delays, and timing functions in both utility and arbitrary CSS property syntax.",
    "Auto-fixes only exact, theme-independent built-in Tailwind equivalents (`1px` -> `px`, `0`/`0px` -> `0`/`none`, `fit-content`/`min-content`/`max-content`, `auto`, `100%`/`50%` on size/inset/translate, `rounded-[9999px]`, `100dvh`/`100svh`/`100lvh`/`100vw`, 5%-step `opacity-[...]` and unambiguous color opacity slash modifiers such as `bg-white/[0.5]` -> `bg-white/50`, `aspect-[1/1]`/`aspect-[16/9]`, `leading-[1]`). Arbitrary pixel sizes, `rounded-[50%]`, ambiguous `text-*` slash modifiers, non-5%-step opacities, and glued template interpolations are reported without auto-fixing.",
  ],
  examples: [
    {
      id: "theme-scale-utilities",
      title: "Use theme scale utilities and CSS custom properties",
      outcome: "no-match",
      files: [
        {
          path: "src/card-header.tsx",
          source: '<div className="w-30 text-xs data-[state=open]:bg-accent h-[var(--header-height)]" />',
        },
      ],
      focusPath: "src/card-header.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unscaled-pixel-width",
      title: "Do not use unscaled arbitrary bracket dimensions or slash modifiers",
      outcome: "match",
      files: [{ path: "src/card-header.tsx", source: '<div className="w-[120px] bg-white/[0.08] p-4" />' }],
      focusPath: "src/card-header.tsx",
      expectedCount: 2,
      public: true,
    },
    {
      id: "exact-builtin-autofix",
      scenarioId: "exact-builtin-value",
      title: "Auto-fix exact built-in Tailwind equivalents",
      outcome: "match",
      files: [{ path: "src/chip.tsx", source: '<div className="mt-[1px] max-w-[fit-content] opacity-[0.5] bg-white/[0.5]" />' }],
      fixedFiles: [{ path: "src/chip.tsx", source: '<div className="mt-px max-w-fit opacity-50 bg-white/50" />' }],
      focusPath: "src/chip.tsx",
      expectedCount: 4,
      public: true,
    },
    {
      id: "exact-builtin-fixed",
      scenarioId: "exact-builtin-value",
      title: "Use exact built-in Tailwind scale classes",
      outcome: "no-match",
      files: [{ path: "src/chip.tsx", source: '<div className="mt-px max-w-fit opacity-50 bg-white/50" />' }],
      focusPath: "src/chip.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
