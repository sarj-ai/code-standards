/** @fileoverview no-legacy-viewport-height-class — the documentation and executable examples of `@sarj/no-legacy-viewport-height-class`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_LEGACY_VIEWPORT_HEIGHT_CLASS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary:
    "Prefer dynamic or small viewport height utilities (dvh/svh) over legacy vh/h-screen classes.",
  rationale:
    "Legacy 100vh and h-screen classes ignore dynamic mobile browser address and tool bars, clipping bottom actions or triggering unwanted scrollbars.",
  remediation:
    "Replace h-screen, min-h-screen, max-h-screen, and 100vh arbitrary heights with h-dvh, min-h-dvh, max-h-dvh, or svh equivalents.",
  category: "correctness",
  autofix: "suggestion",
  limitations: [
    "Inspects static Tailwind viewport-height utilities (h-screen, min-h-screen, max-h-screen, 100vh arbitrary heights, and [height]/[min-height]/[max-height]/[block-size] arbitrary properties) in JSX className attributes (including elements with trailing prop spreads) and cn/clsx/cva/tv calls, excluding print: variants. Tests, stories, fixtures, and generated files are excluded.",
  ],
  examples: [
    {
      id: "uses-dynamic-viewport-height",
      title: "Use dynamic viewport height",
      outcome: "no-match",
      files: [{ path: "src/shell.tsx", source: '<main className="min-h-dvh flex flex-col" />' }],
      focusPath: "src/shell.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-legacy-h-screen",
      title: "Reject legacy h-screen utility",
      outcome: "match",
      files: [{ path: "src/shell.tsx", source: '<main className="min-h-screen flex flex-col" />' }],
      focusPath: "src/shell.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
