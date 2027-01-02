/** @fileoverview no-obsolete-svg-focusable — the documentation and executable examples of `@sarj/no-obsolete-svg-focusable`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_OBSOLETE_SVG_FOCUSABLE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Disallow the obsolete Internet Explorer `focusable` attribute on SVG elements.",
  rationale:
    "SVG Tiny 1.2's `focusable` attribute was only implemented by Internet Explorer 9-11 as a workaround for IE focusing inline `<svg>` elements during Tab navigation. SVG 2 dropped `focusable` in favor of standard HTML `tabindex`, and Chrome, Firefox, and Safari never supported it. Leaving `focusable=\"false\"` on inline icons adds dead markup that does nothing in modern browsers.",
  remediation:
    "Remove `focusable=\"false\"` or `focusable=\"auto\"` from `<svg>` elements (safe autofix). When an inline `<svg>` intentionally needs to be focusable, use `tabIndex={0}` instead of `focusable=\"true\"`.",
  category: "maintainability",
  requiresTypeInformation: false,
  autofix: "safe",
  limitations: [
    "Checks intrinsic `<svg>` elements and Framer Motion `<motion.svg>` / `<m.svg>` elements. Custom PascalCase components such as `<Icon focusable=\"false\" />` are ignored because `focusable` may be a component prop.",
    "Autofix removes `focusable=\"false\"`, `focusable={false}`, and `focusable=\"auto\"` only. `focusable=\"true\"`, boolean shorthand `focusable`, and dynamic expressions are reported without autofix because keyboard focusability may require `tabIndex`.",
  ],
  references: [
    "https://svgwg.org/svg2-draft/interact.html#Focus",
    "https://developer.mozilla.org/en-US/docs/Web/HTML/Global_attributes/tabindex",
  ],
  examples: [
    {
      id: "clean-decorative-svg",
      scenarioId: "svg-focusable-false",
      title: "Omit focusable on decorative inline SVG",
      outcome: "no-match",
      files: [
        {
          path: "src/check-icon.tsx",
          source:
            'export function CheckIcon() {\n  return (\n    <svg aria-hidden="true" viewBox="0 0 24 24">\n      <path d="M5 12l5 5L20 7" />\n    </svg>\n  );\n}\n',
        },
      ],
      focusPath: "src/check-icon.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "obsolete-focusable-false",
      scenarioId: "svg-focusable-false",
      title: "Report obsolete focusable=\"false\" on SVG",
      outcome: "match",
      files: [
        {
          path: "src/check-icon.tsx",
          source:
            'export function CheckIcon() {\n  return (\n    <svg aria-hidden="true" focusable="false" viewBox="0 0 24 24">\n      <path d="M5 12l5 5L20 7" />\n    </svg>\n  );\n}\n',
        },
      ],
      focusPath: "src/check-icon.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "uses-tabindex-instead-of-focusable-true",
      scenarioId: "svg-focusable-true",
      title: "Use tabIndex when an SVG needs focus",
      outcome: "no-match",
      files: [
        {
          path: "src/chart-canvas.tsx",
          source:
            'export function ChartCanvas() {\n  return <svg aria-label="Trend chart" role="img" tabIndex={0} viewBox="0 0 100 40" />;\n}\n',
        },
      ],
      focusPath: "src/chart-canvas.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "obsolete-focusable-true",
      scenarioId: "svg-focusable-true",
      title: "Report focusable=\"true\" without unsafe removal",
      outcome: "match",
      files: [
        {
          path: "src/chart-canvas.tsx",
          source:
            'export function ChartCanvas() {\n  return <svg aria-label="Trend chart" focusable="true" role="img" viewBox="0 0 100 40" />;\n}\n',
        },
      ],
      focusPath: "src/chart-canvas.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-custom-component-prop",
      title: "Accept a focusable prop on a custom React component",
      outcome: "no-match",
      files: [
        {
          path: "src/icon-wrapper.tsx",
          source:
            'function Icon({ focusable }: { readonly focusable?: boolean }) {\n  return <span data-focusable={String(focusable)} />;\n}\n\nexport function IconWrapper() {\n  return <Icon focusable={false} />;\n}\n',
        },
      ],
      focusPath: "src/icon-wrapper.tsx",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
