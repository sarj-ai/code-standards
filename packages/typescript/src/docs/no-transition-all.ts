/** @fileoverview no-transition-all — the documentation and executable examples of `@sarj/no-transition-all`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_TRANSITION_ALL_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Avoid transition-all in Tailwind classes; transition specific properties instead.",
  rationale:
    "transition-all animates layout and paint properties unintentionally whenever styles change, causing jank, frame drops, and surprising animations on resize or theme switches.",
  remediation:
    "Replace transition-all with a targeted transition utility such as transition-colors, transition-opacity, transition-transform, or transition-[width,opacity].",
  category: "performance",
  limitations: [
    "Inspects static Tailwind class tokens (transition-all, transition-[all], [transition:all...], and [transition-property:all]) in JSX className attributes (including elements with trailing prop spreads) and cn/clsx/cva/tv calls. Tests, stories, fixtures, and generated files are excluded.",
    "Checks explicit all in static inline JSX transition and transitionProperty values.",
    "Follows direct JSX className references to earlier local const strings, including aliases, and reports each offending utility once at the string initializer. Imported and runtime-computed class strings are outside this check.",
  ],
  examples: [
    {
      id: "uses-targeted-transition",
      title: "Transition specific properties",
      outcome: "no-match",
      files: [{ path: "src/button.tsx", source: '<button className="transition-colors duration-150" />' }],
      focusPath: "src/button.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-transition-all",
      title: "Reject transition-all utility",
      outcome: "match",
      files: [{ path: "src/button.tsx", source: '<button className="transition-all duration-150" />' }],
      focusPath: "src/button.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
