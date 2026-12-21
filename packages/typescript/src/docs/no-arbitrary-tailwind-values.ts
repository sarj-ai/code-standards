/** @fileoverview no-arbitrary-tailwind-values — the documentation and executable examples of `@sarj/no-arbitrary-tailwind-values`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_ARBITRARY_TAILWIND_VALUES_DOCUMENTATION = {
  defaultLevel: "error",
  requiresTypeInformation: false,
  summary: "Disallow unscaled arbitrary bracket Tailwind utility values outside design tokens.",
  rationale: "Arbitrary pixel and magic values bypass the spacing, typography, and radius scales and cause visual drift.",
  remediation: "Replace arbitrary bracket values with standard Tailwind scale utilities or CSS custom-property tokens (`var(--...)`).",
  category: "maintainability",
  limitations: [
    "Allows CSS custom-property tokens (`var(--...)`), `env(...)`, `url(...)`, variant selectors (`data-[...]:`, `aria-[...]:`, `[&_svg]:`), and configured `allowedPrefixes` (default `grid-cols-`, `grid-rows-`). Design-system primitives under `components/ui/**` and `design-system/**`, tests, stories, and generated files are excluded.",
    "Allows explicit transition properties such as `transition-[width,height]`. Checks transition durations, delays, and timing functions in both utility and arbitrary CSS property syntax.",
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
      title: "Do not use unscaled arbitrary bracket dimensions",
      outcome: "match",
      files: [{ path: "src/card-header.tsx", source: '<div className="w-[120px] p-4" />' }],
      focusPath: "src/card-header.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
