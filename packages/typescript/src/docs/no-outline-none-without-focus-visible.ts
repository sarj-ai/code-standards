/** @fileoverview no-outline-none-without-focus-visible — the documentation and executable examples of `@sarj/no-outline-none-without-focus-visible`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_OUTLINE_NONE_WITHOUT_FOCUS_VISIBLE_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Pair outline-none or outline-0 with a visible focus-visible indicator.",
  rationale:
    "Removing the browser focus outline without providing an explicit focus-visible replacement leaves keyboard users unable to tell which control has focus.",
  remediation:
    "Add a focus-visible: ring, outline, or border utility (for example, focus-visible:ring-2 focus-visible:ring-ring) alongside outline-none, provide a visible focus indicator on an enclosing element that matches the focused control, or remove outline-none.",
  category: "correctness",
  limitations: [
    "Inspects static Tailwind class tokens in JSX className attributes (including elements with trailing prop spreads) and cn/clsx/cva/tv calls, covering standard utilities (outline-none, outline-0, outline-hidden) and arbitrary outline suppressions (outline-[0], outline-[none], [outline:none], [outline-style:none], [outline-width:0]).",
    "Accepts visible ring, outline, border, shadow, background, or underline indicators paired via focus-visible:, focus:, focus-within:, has-[...:focus...]:, data-focus-visible:, or data-highlighted: variants, as well as data-selected:/aria-selected: on selectable item primitives (*.Item, *.Option, or option/menuitem/treeitem roles) and focus-within:/has-[...:focus...]: indicators on enclosing JSX ancestors within the same component. Color utilities with an explicit zero-opacity modifier do not count as visible indicators.",
    "Skips disabled:/print: variants, descendant-selector variants (such as [&_.child]:, *:, and **:), elements with negative tabIndex, overlay container primitives (*.Popup, *.Content, *.Positioner, *.Panel, *.List), and test, story, fixture, and generated files. Does not follow classes injected via external variables or stylesheets.",
  ],
  examples: [
    {
      id: "paired-focus-visible-ring",
      title: "Pair outline-none with focus-visible ring",
      outcome: "no-match",
      files: [
        {
          path: "src/button.tsx",
          source:
            '<button className="outline-none focus-visible:ring-2 focus-visible:ring-ring" />',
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
