/** @fileoverview no-bloated-classname — the documentation and executable examples of `@sarj/no-bloated-classname`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_BLOATED_CLASSNAME_DOCUMENTATION = {
  defaultLevel: "warning",
  requiresTypeInformation: false,
  summary: "Disallow overly complex inline className strings outside design-system primitives and variant definitions.",
  rationale: "Utility soups spanning dozens of classes hide visual intent, duplicate styling across screens, and resist consistent refactoring.",
  remediation: "Extract repeated or dense utility strings into semantic `cva` variants, a reusable component primitive, or a scoped CSS module for component-specific styling.",
  category: "maintainability",
  limitations: [
    "Checks static string, template, conditional, logical, array, and compositor object-key fragments on JSX `className` attributes (default limit: 14 classes or 180 characters). `cva`/`tv` definitions, design-system primitives under `components/ui/**` and `design-system/**`, tests, stories, and generated files are excluded.",
  ],
  examples: [
    {
      id: "concise-classname",
      title: "Keep inline className lists concise",
      outcome: "no-match",
      files: [{ path: "src/save-bar.tsx", source: '<div className="flex items-center justify-between gap-4 rounded-lg border bg-card px-4 py-3" />' }],
      focusPath: "src/save-bar.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "bloated-utility-soup",
      title: "Do not inline sprawling utility soups",
      outcome: "match",
      files: [
        {
          path: "src/save-bar.tsx",
          source:
            '<div className="fixed inset-x-0 bottom-0 z-40 flex items-center justify-between gap-4 border-t bg-card px-6 py-4 text-sm font-medium text-foreground shadow-lg backdrop-blur-sm transition-opacity" />',
        },
      ],
      focusPath: "src/save-bar.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
