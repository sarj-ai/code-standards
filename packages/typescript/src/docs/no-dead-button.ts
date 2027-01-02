/** @fileoverview no-dead-button — the documentation and executable examples of `@sarj/no-dead-button`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_DEAD_BUTTON_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Disallow a button that does nothing when it is pressed.",
  rationale:
    "A button without a handler looks like every other button. It takes the focus with the keyboard, a screen reader announces it, and pressing it does nothing. People press it again or think that the product is broken.",
  remediation:
    "Give the button its action, set `type=\"submit\"` if it submits an enclosing form, or use a link when it opens a page. If the action does not exist yet, leave the button out, or set `disabled` and say why next to it. If it only belongs to a picture of an interface, such as a phone in a presentation, use a `<span>` or `<div>` without `role=\"button\"`, or put `inert` on the whole picture, which also hides it from screen readers.",
  category: "correctness",
  limitations: [
    "Checks native `<button>`, `motion.button`, `m.button`, intrinsic elements with `role=\"button\"`, and same-file wrapper components that unconditionally render a button and forward a top-level optional handler prop directly to it without guarding it. An imported `<Button>` component without a handler is not checked.",
    "The button is reported only when each of its attributes is about its look, its accessible name, animation, a test, a static falsy guard (`disabled={false}`, `aria-hidden=\"false\"`, `inert={false}`), or an empty handler (`onClick={() => {}}`, `onClick={undefined}`). A spread, `ref`, `id`, `name`, `form`, `disabled`, `popoverTarget`, `commandFor`, a custom `data-` attribute or any other attribute keeps the rule silent, because it can give the button a purpose.",
    "The types `submit` and `reset` and a computed type are not checked. A native button without a type submits a form around it. It is therefore not reported in a `<form>` or in a component of this file that is used in one, nor in a component using form hooks, named form fields, or with `Form`, `Field` or `Submit` in its name, because the form can be in another file.",
    "The rule stays silent when something around the button may act for it: an element that handles clicks, keys, touch, or tap, a link, a label, `asChild`, a spread, a sibling revealed on `:hover`/`:focus`, or a component named like Trigger, Close, Link, Toggle or Tooltip. The same holds for a button that is passed as a prop, is hidden or inert (including via a same-file wrapper), or is the whole content of an exported component. Uses of a component in the same file are followed; uses in other files are not.",
    "An imported wrapper around a single button with a neutral name stays silent because it may clone the child; known pass-through wrappers (such as `Card`, `Box`, `Flex`, `AnimatePresence`) and same-file pass-through wrappers are checked.",
    "A file that listens for clicks or keys on the page and also searches the page for buttons, or references the button's class in a CSS selector, is skipped. A listener in another file that finds the button by its class is not seen.",
    "Files that import a mail, PDF or server renderer are excluded, like generated files, tests and stories.",
  ],
  examples: [
    {
      id: "button-without-action",
      scenarioId: "share",
      title: "The button to share does nothing",
      outcome: "match",
      files: [
        {
          path: "src/receipt.tsx",
          source: "export function Receipt({ total }) {\n  return (\n    <section>\n      <p>{total}</p>\n      <button type=\"button\" className=\"rounded-full border\">Share</button>\n    </section>\n  );\n}",
        },
      ],
      focusPath: "src/receipt.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "button-with-action",
      scenarioId: "share",
      title: "The button shares the receipt",
      outcome: "no-match",
      files: [
        {
          path: "src/receipt.tsx",
          source: "export function Receipt({ total, share }) {\n  return (\n    <section>\n      <p>{total}</p>\n      <button type=\"button\" className=\"rounded-full border\" onClick={share}>Share</button>\n    </section>\n  );\n}",
        },
      ],
      focusPath: "src/receipt.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
