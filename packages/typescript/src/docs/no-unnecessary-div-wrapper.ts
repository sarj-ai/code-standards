/** @fileoverview no-unnecessary-div-wrapper — the documentation and executable examples of `@sarj/no-unnecessary-div-wrapper`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNNECESSARY_DIV_WRAPPER_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Avoid bare unstyled div wrappers around a single JSX element.",
  rationale: "A `<div>` around a single JSX element adds a DOM node. Remove it when the parent layout, CSS selectors, and semantics do not depend on it.",
  remediation: "Render the inner JSX element directly when the wrapper serves no purpose. The suggestion applies in JSX child positions and groups nested or adjacent removals of attribute-free `<div>` elements with no comments in the removed source.",
  category: "maintainability",
  autofix: "suggestion",
  limitations: [
    "Reports `<div>` elements with no attributes or recognized empty `className` and `style` values. The sole meaningful child must be a JSX element.",
    "Skips wrappers that stop a flex or grid parent from stretching the child. Beside siblings in any other parent, it also skips a child that is a component or an inline element, because the wrapper may give that child its own row.",
    "Ignores multiline JSX indentation and JSX comments when counting children. Rendered text, including inline spaces and whitespace entities, counts as a child.",
    "Suggestions are available in files without inline lint disable or enable directives. This preserves directive targets and keeps grouped suggestions from editing suppressed wrappers.",
    "Review the suggestion in context. An unstyled wrapper can still participate in layout or be targeted by selectors.",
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
