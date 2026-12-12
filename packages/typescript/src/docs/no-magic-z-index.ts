/** @fileoverview no-magic-z-index — the documentation and executable examples of `@sarj/no-magic-z-index`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_MAGIC_Z_INDEX_DOCUMENTATION = {
  defaultLevel: "warning",
  requiresTypeInformation: false,
  summary: "Disallow arbitrary z-index utilities and high numeric inline zIndex values outside overlay primitives.",
  rationale: "Ad-hoc z-index values like `z-[9999]` trigger stacking-context arms races across modals, popovers, and sticky headers.",
  remediation: "Use the standard Tailwind `z-0`–`z-50` scale, a CSS custom-property token (`z-[var(--z-overlay)]`), or a shared overlay primitive.",
  category: "maintainability",
  limitations: [
    "Allows CSS custom-property z-index values (`z-[var(--...)]`) and inline `zIndex` values up to `maxZIndex` (default 50). Design-system primitives under `components/ui/**` and `design-system/**`, tests, stories, and generated files are excluded.",
  ],
  examples: [
    {
      id: "scale-z-index",
      title: "Use standard Tailwind z-index scale or CSS token",
      outcome: "no-match",
      files: [{ path: "src/sticky-header.tsx", source: '<header className="sticky top-0 z-20 bg-background" />' }],
      focusPath: "src/sticky-header.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "arbitrary-z-index",
      title: "Do not use arbitrary magic z-index utilities",
      outcome: "match",
      files: [{ path: "src/sticky-header.tsx", source: '<header className="sticky top-0 z-[9999] bg-background" />' }],
      focusPath: "src/sticky-header.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "high-inline-z-index",
      scenarioId: "inline-z-index",
      title: "Do not set high numeric inline zIndex",
      outcome: "match",
      files: [{ path: "src/floating-bar.tsx", source: '<div style={{ zIndex: 999 }} />' }],
      focusPath: "src/floating-bar.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "bounded-inline-z-index",
      scenarioId: "inline-z-index",
      title: "Keep stacking layers within the design system scale",
      outcome: "no-match",
      files: [{ path: "src/floating-bar.tsx", source: '<div className="z-30" />' }],
      focusPath: "src/floating-bar.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
