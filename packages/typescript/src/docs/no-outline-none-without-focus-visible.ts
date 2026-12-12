/** @fileoverview no-outline-none-without-focus-visible — the documentation and executable examples of `@sarj/no-outline-none-without-focus-visible`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_OUTLINE_NONE_WITHOUT_FOCUS_VISIBLE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Pair outline-none or outline-0 with a visible focus-visible indicator.",
  rationale:
    "Removing the browser focus outline without providing an explicit focus-visible replacement leaves keyboard users unable to tell which control has focus.",
  remediation:
    "Add a focus-visible: ring, outline, or border utility (for example, focus-visible:ring-2 focus-visible:ring-ring) alongside outline-none, or remove outline-none.",
  category: "correctness",
  limitations: [
    "Inspects static Tailwind class tokens in JSX className attributes and cn/clsx/cva/tv calls. Does not follow classes injected via external variables or stylesheets. Tests, stories, fixtures, and generated files are excluded.",
  ],
  examples: [
    {
      id: "paired-focus-visible-ring",
      title: "Pair outline-none with focus-visible ring",
      outcome: "no-match",
      files: [
        {
          path: "src/button.tsx",
          source: '<button className="outline-none focus-visible:ring-2 focus-visible:ring-ring" />',
        },
      ],
      focusPath: "src/button.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-bare-outline-none",
      title: "Reject outline-none without focus-visible indicator",
      outcome: "match",
      files: [{ path: "src/button.tsx", source: '<button className="outline-none rounded-md" />' }],
      focusPath: "src/button.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
