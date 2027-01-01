/** @fileoverview prefer-form-submit — the documentation and executable examples of `@sarj/prefer-form-submit`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_FORM_SUBMIT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Submit a text field through its form instead of a separate Enter handler.",
  rationale:
    "`onKeyDown={(e) => e.key === \"Enter\" && search()}` on a field, beside a button with `onClick={search}`, is a form written by hand with two entrances. The button's `disabled` does not stop Enter, so a request goes out twice or with input the button would refuse. Enter also confirms a word in Japanese, Chinese and Korean input, and the handler sends the unfinished text. A form has neither problem: the browser sends Enter to the submit button, unless it is disabled or text is being composed.",
  remediation:
    "Put the field and the button in a `<form>`, move the action to `onSubmit` with `event.preventDefault()`, make the button `type=\"submit\"`, and delete `onKeyDown` and `onClick`. Give other buttons in the form `type=\"button\"`.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Reports an `input` of a text type, or a component named `Input`, whose inline key handler calls a function only when the key is Enter, when a button in the same JSX tree makes the same call on click. A button is a `button` or `motion.button` element, a component whose name ends in `Button`, or a component with `type=\"button\"` or `type=\"submit\"`.",
    "Both calls must have the same arguments. A handler passed by name, a call in a nested function, a state setter and an imported function are not compared.",
    "Silent inside a `form` or a component whose name ends in `Form`, because forms cannot nest, and when the handler calls `preventDefault()`, which usually keeps an outer form from submitting. A form around the component in another file is not seen: there, keep the handler and add `preventDefault()`.",
    "A `textarea` is left out, because there Enter also starts a new line.",
    "There is no fix: the form becomes a new element in the layout.",
  ],
  references: [
    "https://html.spec.whatwg.org/multipage/form-control-infrastructure.html#implicit-submission",
  ],
  examples: [
    {
      id: "form-submit",
      title: "Let the form send Enter to its button",
      outcome: "no-match",
      files: [{ path: "src/ticket-search.tsx", source: 'export function TicketSearch({ ticket, onChange, onLookup }) {\n  return (\n    <form onSubmit={(event) => { event.preventDefault(); onLookup(); }}>\n      <input aria-label="Ticket" value={ticket} onChange={onChange} />\n      <button type="submit" disabled={ticket === ""}>Look up</button>\n    </form>\n  );\n}\n' }],
      focusPath: "src/ticket-search.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "enter-handler",
      title: "Do not run the button's action from a key handler",
      outcome: "match",
      files: [{ path: "src/ticket-search.tsx", source: 'export function TicketSearch({ ticket, onChange, onLookup }) {\n  return (\n    <div>\n      <input aria-label="Ticket" value={ticket} onChange={onChange} onKeyDown={(event) => event.key === "Enter" && onLookup()} />\n      <button type="button" disabled={ticket === ""} onClick={onLookup}>Look up</button>\n    </div>\n  );\n}\n' }],
      focusPath: "src/ticket-search.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
