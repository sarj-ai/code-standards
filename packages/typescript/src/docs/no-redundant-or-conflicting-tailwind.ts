/** @fileoverview no-redundant-or-conflicting-tailwind — the documentation and executable examples of `@sarj/no-redundant-or-conflicting-tailwind`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_REDUNDANT_OR_CONFLICTING_TAILWIND_DOCUMENTATION = {
  defaultLevel: "error",
  requiresTypeInformation: false,
  autofix: "safe",
  summary: "Disallow duplicate or mutually conflicting Tailwind utility classes on the same variant.",
  rationale: "Duplicate utilities add noise and conflicting utilities on the same variant depend silently on generated CSS source order.",
  remediation: "Remove exact duplicate classes (auto-fixable) and keep only the intended utility for each CSS property and variant.",
  category: "correctness",
  limitations: [
    "Only compares tokens sharing the exact same variant prefix within a single unconditional class list; responsive variants (`sm:p-2` vs `p-4`), shorthand utilities with axis-specific overrides (`p-2` with `px-4`, `size-auto` with `w-full`), and conditional branches do not conflict. Only exact duplicate tokens in plain literals are auto-fixed. On a component, a duplicate stays when removing it would change which class comes last. Tests, stories, and generated files are excluded.",
  ],
  examples: [
    {
      id: "clean-distinct-utilities",
      title: "Allow distinct utilities and different variants",
      outcome: "no-match",
      files: [{ path: "src/panel.tsx", source: '<div className="flex items-center p-2 px-4 sm:p-6 text-sm text-muted-foreground size-auto w-full" />' }],
      focusPath: "src/panel.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "conflicting-padding",
      title: "Do not declare conflicting utilities on the same variant",
      outcome: "match",
      files: [{ path: "src/panel.tsx", source: '<div className="p-2 p-4" />' }],
      focusPath: "src/panel.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "duplicate-class-autofix",
      scenarioId: "duplicate-class",
      title: "Remove exact duplicate Tailwind classes",
      outcome: "match",
      files: [{ path: "src/row.tsx", source: '<div className="flex items-center flex" />' }],
      fixedFiles: [{ path: "src/row.tsx", source: '<div className="flex items-center" />' }],
      focusPath: "src/row.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "deduplicated-row",
      scenarioId: "duplicate-class",
      title: "Keep each utility once",
      outcome: "no-match",
      files: [{ path: "src/row.tsx", source: '<div className="flex items-center" />' }],
      focusPath: "src/row.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
