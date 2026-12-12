/** @fileoverview no-unnecessary-div-wrapper — the documentation and executable examples of `@sarj/no-unnecessary-div-wrapper`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNNECESSARY_DIV_WRAPPER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Avoid bare unstyled div wrappers around a single JSX element.",
  rationale: "An unstyled `<div>` with no attributes wrapping a single JSX element adds dead DOM nodes, deepens layout trees, and obscures component hierarchy without carrying layout or semantic meaning.",
  remediation: "Render the inner JSX element directly, or add the `className`, layout, ARIA, or ref attribute that requires the wrapper `<div>`.",
  category: "maintainability",
  limitations: [
    "Reports only `<div>` elements with zero attributes whose sole meaningful child (ignoring whitespace text and empty JSX comment containers) is another JSX element.",
    "Skips `<div>` wrappers around text, multiple children, dynamic expressions, or any element carrying attributes (`className`, `id`, `key`, `ref`, `style`, `role`, `data-*`, `aria-*`, or event handlers).",
  ],
  examples: [
    {
      id: "styled-or-direct",
      title: "Render the child directly or style the wrapper",
      outcome: "no-match",
      files: [{ path: "src/panel.tsx", source: "export function Panel() {\n  return <section className=\"p-4\"><article>Content</article></section>;\n}\n" }],
      focusPath: "src/panel.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "bare-div-wrapper",
      title: "Remove bare div wrapping a single element",
      outcome: "match",
      files: [{ path: "src/panel.tsx", source: "export function Panel() {\n  return <div><article>Content</article></div>;\n}\n" }],
      focusPath: "src/panel.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
