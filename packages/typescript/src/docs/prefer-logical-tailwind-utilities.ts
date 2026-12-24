/** @fileoverview prefer-logical-tailwind-utilities — the documentation and executable examples of `@sarj/prefer-logical-tailwind-utilities`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_LOGICAL_TAILWIND_UTILITIES_DOCUMENTATION = {
  defaultLevel: "error",
  summary:
    "Prefer logical Tailwind utilities over physical left/right utilities for RTL-safe layouts.",
  rationale:
    "Physical spacing, alignment, border, radius, scroll, and inset utilities stay pinned to one physical side when reading direction changes, breaking Arabic and other RTL interfaces.",
  remediation:
    "Use the suggested logical utility (ms-/me-, ps-/pe-, text-start/text-end, start-/end-, border-s-/border-e-, rounded-s-/rounded-e-, scroll-ms-/scroll-ps-); retain intentional physical geometry through allowUtilities or an explicit rtl:/ltr: variant.",
  category: "correctness",
  autofix: "suggestion",
  limitations: [
    "Shared presets enable this rule at warning severity with checkInsets:true. Explicit rtl:/ltr: variants are exempt, and so is a half offset that a matching translate centers (left-1/2 with -translate-x-1/2), because translate does not follow the reading direction. Classes for a physical side are exempt too: a data-[side=left] variant and any inset beside one, a branch that compares a side variable with left or right, and an inset whose value or matching translate-x reads a custom property named for the same side (left-(--menu-left)). Reviewed suggestions replace complete unescaped string literals and preserve variants, whitespace, and important markers.",
    "Inspects JSX className values that a later spread cannot override (a rest binding that already took className out cannot) as well as cn(), clsx(), cva(), tv(), cx(), twMerge(), and classnames() calls. Dynamic identifier references and raw CSS are not inferred. Tests, stories, fixtures, and generated files are excluded.",
  ],
  examples: [
    {
      id: "physical-spacing",
      title: "Mirror layout spacing",
      outcome: "match",
      files: [{ path: "src/layout.tsx", source: '<div className="ml-2" />' }],
      focusPath: "src/layout.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "logical-spacing",
      title: "Use direction-aware spacing",
      outcome: "no-match",
      files: [{ path: "src/layout.tsx", source: '<div className="ms-2" />' }],
      focusPath: "src/layout.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
