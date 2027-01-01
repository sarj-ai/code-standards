/** @fileoverview no-keyless-composite-role — the documentation and executable examples of `@sarj/no-keyless-composite-role`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_KEYLESS_COMPOSITE_ROLE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Disallow the roles `tablist` and `menu` on elements without arrow keys.",
  rationale:
    "With `role=\"tablist\"` or `role=\"menu\"`, a screen reader announces \"tab, 1 of 4\" or \"menu\", and its user presses the arrow keys to move. In a hand-written one nothing happens. With real buttons Tab and Enter still work, so nobody is locked out, but plain buttons would have been clearer.",
  remediation:
    "A row of buttons that filters a list or picks a day is not a set of tabs: drop `role=\"tablist\"`, `role=\"tab\"` and `aria-selected`, and use buttons with `aria-pressed` in a `<fieldset aria-label>` (with `min-w-0` if the row scrolls). For real tabs or a real menu use components that bring the keys and the focus, such as Tabs and DropdownMenu of shadcn. A menu can also be a plain list of buttons or links: then drop its roles and the `aria-haspopup` on the button that opens it. Adding `tabIndex={-1}` to the other tabs without the keys makes it worse, because then they can't be reached at all.",
  category: "correctness",
  limitations: [
    "Only `tablist` and `menu` are checked. For `radio`, `listbox` and `dialog`, `jsx-a11y/prefer-tag-over-role` already names a native element.",
    "The group must be a native or `motion` element, not a custom element or inside one, with the role written out. Its items must be native elements, components whose name ends in `Button` or `Press`, or, in a menu, `Link`. Components and constants of the same file are followed. When all items come from another file, the rule stays silent, although such tabs may lack the keys too.",
    "Arrow keys are searched in the whole file: `\"ArrowLeft\"` and the like as a value or an object key, a hook whose name has Arrow, Focus (but not FocusTrap), Key, Roving or Tabs in it or that ends like `useListNavigation`, and a component such as RovingFocusGroup, Composite, FocusZone, KeyboardNav or Slot. So a good tablist hides a bad one in the same file, and so does an unrelated use of the arrow keys.",
    "A key handler on the group, in it or around it, or a `keydown` listener in the file, also silences the rule when it is unknown here or hands the event or its key on. A handler that only compares the key with written keys such as `\"Escape\"` does not, if it reads `event.key` or `{ key }` from its parameter.",
    "The rule stays silent for a spread on the group or an item, a computed role, a `ref` that comes from elsewhere or whose element is stored or passed on, a group that is passed as a prop or is the child of a component with `asChild`, a hidden group, tabs that are links, items that nobody can press, and a single fixed item.",
    "Keys that a parent in another file, `cloneElement`, a ref on an item, an assignment to `onkeydown`, a key library without a hook or the `focusgroup` attribute adds are not seen, so that group is reported. Neither are keys that a shared button handles itself.",
    "It does not check that the arrow keys move the focus, or that only one item can be reached with Tab.",
    "Generated files, tests and stories are excluded.",
  ],
  examples: [
    {
      id: "filter-called-tabs",
      scenarioId: "filter",
      title: "A filter that is announced as tabs",
      outcome: "match",
      files: [
        {
          path: "src/status-filter.tsx",
          source: "export function StatusFilter({ items, value, onChange }) {\n  return (\n    <div aria-label=\"Status\" role=\"tablist\">\n      {items.map((item) => (\n        <button aria-selected={item.id === value} key={item.id} onClick={() => onChange(item.id)} role=\"tab\">{item.label}</button>\n      ))}\n    </div>\n  );\n}",
        },
      ],
      focusPath: "src/status-filter.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "pressed-buttons",
      scenarioId: "filter",
      title: "Plain buttons that tell which one is chosen",
      outcome: "no-match",
      files: [
        {
          path: "src/status-filter.tsx",
          source: "export function StatusFilter({ items, value, onChange }) {\n  return (\n    <fieldset aria-label=\"Status\">\n      {items.map((item) => (\n        <button aria-pressed={item.id === value} key={item.id} onClick={() => onChange(item.id)}>{item.label}</button>\n      ))}\n    </fieldset>\n  );\n}",
        },
      ],
      focusPath: "src/status-filter.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
