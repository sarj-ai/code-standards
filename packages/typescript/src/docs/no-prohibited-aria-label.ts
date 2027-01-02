/** @fileoverview no-prohibited-aria-label — the documentation and executable examples of `@sarj/no-prohibited-aria-label`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_PROHIBITED_ARIA_LABEL_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Disallow aria-label and aria-labelledby on generic HTML elements without a nameable ARIA role.",
  rationale:
    "WAI-ARIA 1.2 and HTML-AAM prohibit `aria-label` and `aria-labelledby` on elements whose implicit role forbids author naming, including `<div>`, `<span>`, `<p>`, `<code>`, `<pre>`, `<em>`, `<strong>`, `<time>`, and related inline text elements. Assistive technologies ignore or inconsistently drop accessible names on generic roles, leaving loading skeletons, status indicators, and empty-cell placeholders silently unannounced.",
  remediation:
    "Switch to a semantic HTML element with an implicit nameable role (such as `<output>` for loading status or `<section>` for a labeled region), add an explicit nameable ARIA `role` where no native element applies (such as `role=\"note\"`), or render visually hidden text (`sr-only`) alongside `aria-hidden=\"true\"` on decorative symbols.",
  category: "correctness",
  requiresTypeInformation: false,
  autofix: "none",
  limitations: [
    "Checks intrinsic HTML elements whose implicit role prohibits naming (`div`, `span`, `p`, `code`, `pre`, `em`, `strong`, `small`, `time`, `mark`, `del`, `ins`, `sub`, `sup`, `caption`, and related phrasing elements) as well as Framer Motion `motion.*` / `m.*` counterparts.",
    "Skips elements with any explicit `role` attribute (explicit `role=\"none\"` / `role=\"presentation\"` is already checked by `jsx-a11y/role-supports-aria-props`), elements with JSX prop spreads that may forward a `role`, custom PascalCase components, and empty or nullish label values.",
    "No autofix is provided because choosing between `<output>`, `<section>`, `role=\"note\"`, or visually hidden text depends on the element's accessibility contract.",
  ],
  references: [
    "https://www.w3.org/TR/wai-aria-1.2/#namefromprohibited",
    "https://www.w3.org/TR/html-aria/#docconformance",
  ],
  examples: [
    {
      id: "loading-skeleton-with-output-element",
      scenarioId: "loading-skeleton",
      title: "Use semantic <output> for a labeled loading skeleton",
      outcome: "no-match",
      files: [
        {
          path: "src/loading-panel.tsx",
          source:
            'export function LoadingPanel() {\n  return (\n    <output aria-busy="true" aria-label="Loading report options" className="block">\n      <div className="h-8 w-64" />\n    </output>\n  );\n}\n',
        },
      ],
      focusPath: "src/loading-panel.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "loading-skeleton-missing-role",
      scenarioId: "loading-skeleton",
      title: "Report aria-label on a generic div without a role",
      outcome: "match",
      files: [
        {
          path: "src/loading-panel.tsx",
          source:
            'export function LoadingPanel() {\n  return (\n    <div aria-busy="true" aria-label="Loading report options">\n      <div className="h-8 w-64" />\n    </div>\n  );\n}\n',
        },
      ],
      focusPath: "src/loading-panel.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "status-dot-with-sr-only-text",
      scenarioId: "status-indicator",
      title: "Use visually hidden text alongside a decorative status dot",
      outcome: "no-match",
      files: [
        {
          path: "src/status-dot.tsx",
          source:
            'export function StatusDot() {\n  return (\n    <span>\n      <span aria-hidden="true" className="size-1.5 rounded-full" />\n      <span className="sr-only">Edited</span>\n    </span>\n  );\n}\n',
        },
      ],
      focusPath: "src/status-dot.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "status-dot-missing-role",
      scenarioId: "status-indicator",
      title: "Report aria-label on a bare span indicator",
      outcome: "match",
      files: [
        {
          path: "src/status-dot.tsx",
          source:
            'export function StatusDot() {\n  return <span aria-label="Edited" className="size-1.5 rounded-full" />;\n}\n',
        },
      ],
      focusPath: "src/status-dot.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-semantic-landmark-and-spread",
      title: "Accept nameable semantic elements and spread props",
      outcome: "no-match",
      files: [
        {
          path: "src/labeled-section.tsx",
          source:
            'export function LabeledSection(props: React.HTMLAttributes<HTMLDivElement>) {\n  return (\n    <section aria-label="Summary">\n      <div {...props} aria-label="Forwarded" />\n    </section>\n  );\n}\n',
        },
      ],
      focusPath: "src/labeled-section.tsx",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
