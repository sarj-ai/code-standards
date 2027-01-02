/** @fileoverview no-disabled-viewport-zoom — the documentation and executable examples of `@sarj/no-disabled-viewport-zoom`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_DISABLED_VIEWPORT_ZOOM_DOCUMENTATION = {
  defaultLevel: "warning",
  summary:
    "Do not disable viewport zoom via userScalable: false, maximumScale below 2, or viewport meta directives.",
  rationale:
    "Setting `userScalable: false`, `maximumScale` below 2, `user-scalable=no`/`0`, or `maximum-scale` below 2 prevents mobile and tablet users with low vision from pinch-zooming text and controls, failing WCAG 2.1 Success Criterion 1.4.4 (Resize Text) and Lighthouse accessibility audits.",
  remediation:
    "Remove `userScalable: false` and `maximumScale` (or raise `maximumScale` to at least `2`, and remove `user-scalable=no` / low `maximum-scale` from `<meta name=\"viewport\">`).",
  category: "correctness",
  references: [
    "https://www.w3.org/WAI/WCAG21/Understanding/resize-text.html",
    "https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/meta/name/viewport",
  ],
  limitations: [
    "Checks Next.js `viewport` / `generateViewport` objects (and objects annotated as `Viewport` or pairing `userScalable`/`maximumScale` with another viewport key), legacy `metadata.viewport` strings, and static `<meta name=\"viewport\" content=\"...\">` attributes.",
    "Skips dynamic viewport expressions and non-viewport objects that only declare `maximumScale` or `userScalable` without viewport context.",
    "No autofix is provided because choosing between omitting `maximumScale` or raising the scale cap depends on the layout.",
  ],
  examples: [
    {
      id: "viewport-export-disables-zoom",
      scenarioId: "nextjs-viewport",
      title: "Report Next.js viewport export disabling pinch-to-zoom",
      outcome: "match",
      files: [
        {
          path: "src/app/layout.tsx",
          source: [
            "export const viewport = {",
            '  width: "device-width",',
            "  initialScale: 1,",
            "  maximumScale: 1,",
            "  userScalable: false,",
            "};",
          ].join("\n"),
        },
      ],
      focusPath: "src/app/layout.tsx",
      expectedCount: 2,
      public: true,
    },
    {
      id: "viewport-export-allows-zoom",
      scenarioId: "nextjs-viewport",
      title: "Allow Next.js viewport export without zoom restrictions",
      outcome: "no-match",
      files: [
        {
          path: "src/app/layout.tsx",
          source: [
            "export const viewport = {",
            '  width: "device-width",',
            "  initialScale: 1,",
            "};",
          ].join("\n"),
        },
      ],
      focusPath: "src/app/layout.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "meta-viewport-disables-zoom",
      scenarioId: "meta-viewport",
      title: "Report <meta name=\"viewport\"> blocking user scaling",
      outcome: "match",
      files: [
        {
          path: "src/document-head.tsx",
          source: [
            "export function DocumentHead() {",
            '  return <meta content="width=device-width, initial-scale=1, user-scalable=no" name="viewport" />;',
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/document-head.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "meta-viewport-allows-zoom",
      scenarioId: "meta-viewport",
      title: "Allow accessible <meta name=\"viewport\">",
      outcome: "no-match",
      files: [
        {
          path: "src/document-head.tsx",
          source: [
            "export function DocumentHead() {",
            '  return <meta content="width=device-width, initial-scale=1" name="viewport" />;',
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/document-head.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
