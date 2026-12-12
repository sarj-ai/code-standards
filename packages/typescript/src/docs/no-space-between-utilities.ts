/** @fileoverview no-space-between-utilities — the documentation and executable examples of `@sarj/no-space-between-utilities`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SPACE_BETWEEN_UTILITIES_DOCUMENTATION = {
  defaultLevel: "warning",
  requiresTypeInformation: false,
  autofix: "suggestion",
  summary: "Disallow legacy `space-y-*` and `space-x-*` margin child-combinator utilities in favor of flex or grid `gap-*`.",
  rationale: "`space-*` injects sibling margins that break on wrapped flex rows, conditionally hidden children, CSS `order`, and RTL layouts.",
  remediation: "Use `flex flex-col gap-*`, `flex gap-*`, or `grid gap-*` on the container instead.",
  category: "maintainability",
  limitations: [
    "Checks static string literals, template quasis, and `cn`/`clsx`/`cva`/`tv`/`cx`/`twMerge`/`classnames` calls. Offers a reviewable suggestion on plain string literals for positive non-reverse utilities. Tests, stories, and generated files are excluded.",
  ],
  examples: [
    {
      id: "flex-gap-stack",
      title: "Use flex column gap instead of space-y",
      outcome: "no-match",
      files: [{ path: "src/form-section.tsx", source: '<div className="flex flex-col gap-4" />' }],
      focusPath: "src/form-section.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "legacy-space-y",
      title: "Do not use space-y margin utilities",
      outcome: "match",
      files: [{ path: "src/form-section.tsx", source: '<div className="space-y-4" />' }],
      focusPath: "src/form-section.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
