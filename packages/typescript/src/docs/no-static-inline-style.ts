/** @fileoverview no-static-inline-style — the documentation and executable examples of `@sarj/no-static-inline-style`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_STATIC_INLINE_STYLE_DOCUMENTATION = {
  defaultLevel: "error",
  requiresTypeInformation: false,
  summary: "Disallow static inline JSX style objects whose values can be expressed with CSS classes or tokens.",
  rationale: "Static inline `style` objects bypass the design system, break responsive variants, and cannot be overridden cleanly.",
  remediation: "Move static dimensions, spacing, and typography into Tailwind classes. Give a value outside the scale a named `@theme` token (`--spacing-dialog-body: calc(85dvh - 180px)`) and use its utility (`max-h-dialog-body`). Keep `style` only for CSS custom properties or runtime-computed geometry.",
  category: "maintainability",
  limitations: [
    "Explicitly allows CSS custom properties (`--*`), spread objects, and objects containing at least one runtime-computed non-custom value. Tests, stories, and generated files are excluded.",
  ],
  examples: [
    {
      id: "dynamic-and-custom-props",
      title: "Allow CSS custom properties and dynamic geometry",
      outcome: "no-match",
      files: [
        {
          path: "src/progress-bar.tsx",
          source: 'export const Bar = ({ pct }: { pct: number }) => <div style={{ "--progress": `${pct}%`, width: `${pct}%` }} />;',
        },
      ],
      focusPath: "src/progress-bar.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "static-inline-style",
      title: "Do not use fully static inline styles",
      outcome: "match",
      files: [
        {
          path: "src/progress-bar.tsx",
          source: 'export const Box = () => <div style={{ width: 200, marginTop: "12px" }} />;',
        },
      ],
      focusPath: "src/progress-bar.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
