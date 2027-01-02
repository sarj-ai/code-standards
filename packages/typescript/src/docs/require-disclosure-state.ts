/** @fileoverview require-disclosure-state — the documentation and executable examples of `@sarj/require-disclosure-state`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_DISCLOSURE_STATE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Require a button that shows and hides content to expose its state.",
  rationale:
    "A button that shows and hides a part of the page sounds the same before and after a click. Often only a turned arrow shows the state, and a screen reader does not announce that. Conversely, a toggle button with `aria-pressed` that also swaps its accessible name between states announces contradictory state such as \"Unmute, pressed\" or \"Hide, pressed\".",
  remediation:
    "Set `aria-expanded` on a disclosure button to a value that is true while the content is shown. If the state means closed, as in `collapsed`, negate it. A button that selects something or switches a mode on and off takes `aria-pressed` with a constant accessible name (for example, keep the label \"Mute\" alongside `aria-pressed={muted}`). When the label itself names the next action on a disclosure, use `aria-expanded` instead of `aria-pressed`. A shared accordion, a popover trigger or `<details>` sets the state by itself.",
  category: "correctness",
  limitations: [
    "A native `button`, `motion.button`, `Button`, `Press` and local same-file wrappers that return one of those while spreading their props are checked for missing disclosure state. Imported wrappers with other names, or local wrappers that do not spread props onto a button, are not.",
    "The click must flip a boolean `useState` value of the same component, or add and remove an id in a state that holds one id, a list, a set or a record. A local function between them is followed. State from a reducer is not, and neither is an `if` with a setter in each branch.",
    "A component that gets its state from its caller, or in one destructuring from a hook, is checked when the button calls a prop such as `onToggle` and a prop such as `open` or `expanded` shows the content. A longer name must match: `onToggleDetails` goes with `detailsOpen`, and `onToggleSidebar` goes with `sidebarCollapsed`. It is also checked when it calls a prop with a negated prop, as in `onOpenChange(!open)`. The props must be destructured: `props.onToggle` is not read. A plain `onToggle` is skipped beside a handler such as `onExpand`.",
    "The same component must show and hide JSX by that state outside the button, unless a controlled toggle button visually reflects its open or collapsed prop via a swapped icon or rotating icon without announcing state or receiving a dynamic `aria-label` prop. Content that is hidden by a class, by the `hidden` attribute, by an early return, by a prop of another component or in a child component is not seen. Neither is content that is passed to another component in a prop.",
    "The rule stays silent on missing disclosure state when the button has `aria-expanded`, `aria-pressed`, `aria-checked`, `aria-selected`, `aria-current` or `aria-labelledby`, a spread, `asChild`, `render`, or a role other than `button`. It is also silent when a `Button`, `Press`, or a component inside the button that isn't named as an icon, gets the state in a prop other than one for its look. The same holds for a button that is the child of a component with `asChild`, or that is passed as a prop such as `trigger`.",
    "Any JSX element with a dynamic `aria-pressed` expression is checked to keep a constant accessible name across pressed and unpressed states, resolving the name in precedence order (`aria-label`, then visible children, then `title`) and skipping elements with `aria-labelledby`, static literals, or hidden ancestry. Unrelated conditionals such as locale or loop-variable labels are ignored.",
    "Two different texts for the two states, such as \"Show\" and \"Hide\", are accepted for disclosure buttons without `aria-pressed`, also in a prop of a tooltip component directly around the button. A changing icon or arrow is not, and neither is text that only one state adds. A hidden word that only one state adds, an `aria-describedby` text and a live region are not read either. An `aria-label` replaces the text inside the button.",
    "Content that is a modal dialog, by `aria-modal`, `<dialog>` or a component name that ends in `Dialog` or `Modal`, is not reported, because the dialog is announced itself.",
    "A handler that is chosen by a condition, as in `onClick={ready ? toggle : open}`, is not read.",
    "Two views that replace each other are not reported, and neither is a button inside the content that it closes or one that is disabled in one of the states. A button that a class hides while the content is shown is still reported.",
    "Generated files, tests and stories are excluded.",
  ],
  examples: [
    {
      id: "silent-toggle",
      scenarioId: "panel",
      title: "Only the page changes",
      outcome: "match",
      files: [
        {
          path: "src/details.tsx",
          source: "import { useState } from \"react\";\n\nexport function Details({ title, rows }) {\n  const [open, setOpen] = useState(false);\n  return (\n    <section>\n      <button onClick={() => setOpen((value) => !value)}>{title}</button>\n      {open ? <Rows rows={rows} /> : null}\n    </section>\n  );\n}",
        },
      ],
      focusPath: "src/details.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "announced-toggle",
      scenarioId: "panel",
      title: "The button tells whether the rows are open",
      outcome: "no-match",
      files: [
        {
          path: "src/details.tsx",
          source: "import { useState } from \"react\";\n\nexport function Details({ title, rows }) {\n  const [open, setOpen] = useState(false);\n  return (\n    <section>\n      <button aria-expanded={open} onClick={() => setOpen((value) => !value)}>{title}</button>\n      {open ? <Rows rows={rows} /> : null}\n    </section>\n  );\n}",
        },
      ],
      focusPath: "src/details.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "pressed-changing-label",
      scenarioId: "mute-toggle",
      title: "Toggle button swaps its label alongside aria-pressed",
      outcome: "match",
      files: [
        {
          path: "src/mute-button.tsx",
          source: "export function MuteButton({ muted, onToggle }) {\n  return (\n    <button aria-pressed={muted} onClick={onToggle} type=\"button\">\n      {muted ? \"Unmute\" : \"Mute\"}\n    </button>\n  );\n}",
        },
      ],
      focusPath: "src/mute-button.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "pressed-constant-label",
      scenarioId: "mute-toggle",
      title: "Toggle button keeps a constant label with aria-pressed",
      outcome: "no-match",
      files: [
        {
          path: "src/mute-button.tsx",
          source: "export function MuteButton({ muted, onToggle }) {\n  return (\n    <button aria-pressed={muted} onClick={onToggle} type=\"button\">\n      Mute\n    </button>\n  );\n}",
        },
      ],
      focusPath: "src/mute-button.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
