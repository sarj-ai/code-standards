/** @fileoverview no-tailwind-important — the documentation and executable examples of `@sarj/no-tailwind-important`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_TAILWIND_IMPORTANT_DOCUMENTATION = {
  defaultLevel: "warning",
  requiresTypeInformation: false,
  summary: "Disallow Tailwind important modifiers (`!utility` and `utility!`) that override design-system primitives.",
  rationale: "Important overrides fight shared component variants and create brittle specificity wars across layouts.",
  remediation: "Add a typed variant or size prop to the underlying primitive instead of forcing `!` utility overrides.",
  category: "maintainability",
  limitations: [
    "Checks static string literals, template quasis, and `cn`/`clsx`/`cva`/`tv`/`cx`/`twMerge`/`classnames` calls. Tests, stories, and generated files are excluded.",
  ],
  examples: [
    {
      id: "typed-variant",
      title: "Use a typed variant instead of ! overrides",
      outcome: "no-match",
      files: [{ path: "src/settings-form.tsx", source: '<Button size="auto" className="w-full" />' }],
      focusPath: "src/settings-form.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "v4-trailing-important",
      title: "Do not use Tailwind v4 trailing important overrides",
      outcome: "match",
      files: [{ path: "src/settings-form.tsx", source: '<Button className="h-auto! w-full" />' }],
      focusPath: "src/settings-form.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "v3-prefix-important",
      scenarioId: "v3-prefix",
      title: "Do not use Tailwind v3 prefix important overrides",
      outcome: "match",
      files: [{ path: "src/detail-sheet.tsx", source: '<SheetContent className="sm:!max-w-3xl" />' }],
      focusPath: "src/detail-sheet.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "clean-sheet-width",
      scenarioId: "v3-prefix",
      title: "Configure width with a sheet variant",
      outcome: "no-match",
      files: [{ path: "src/detail-sheet.tsx", source: '<SheetContent size="xl" />' }],
      focusPath: "src/detail-sheet.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
