/** @fileoverview require-field-accessible-name — the documentation and executable examples of `@sarj/require-field-accessible-name`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_FIELD_ACCESSIBLE_NAME_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Require native form fields to have an accessible name.",
  rationale:
    "Text that only sits beside a field does not name it. A screen reader then announces \"slider, 5000\" or \"edit text\", and pressing the text does not focus the field.",
  remediation:
    "Put the field and its text inside one `<label>`. If the layout prevents that, link them with `htmlFor` and an `id` from `useId`. In a list, call `useId` once at the top of the component and add the key of the row, as in `${id}-${row.key}`. Use `aria-label` when no text is visible.",
  category: "correctness",
  limitations: [
    "Native `input`, `select` and `textarea` elements are checked, and so are `Input` and `Textarea` when they are imported from a module that ends in `ui/input` or `ui/textarea`. Other components that draw a field are not.",
    "A `Label` imported from a module that ends in `ui/label` counts like a native `<label>` when it sits right before the field. A label is not reported when it holds another component, or when `aria-labelledby` uses its `id`.",
    "A field with only a placeholder is reported when an unlinked `<label>` sits right before it. Otherwise it is accepted, because browsers fall back to the placeholder as the name.",
    "An `id` on the field counts as a name even if no label in the file uses it, because the label can be in another file. The one exception is a field with an unlinked `<label>` right before it.",
    "The rule stays silent when the name may come from somewhere else: a spread, a dynamic naming attribute, a component around it with a `label` or `legend` prop, the closest component around it with a `title` or `name` prop, a component with a name such as `Field` or `FormControl`, a component with the field as its only child, or a component that returns only the field and icons.",
    "Once a `<label>` has a fixed `htmlFor`, `prefer-shadcn-primitives` may ask you to replace it with the shared `Label` component. Keep the same `htmlFor` when you do.",
    "A component that returns a field together with other content, such as a unit, is reported even if its caller wraps it in a `<label>`. Let it take an `aria-label` or an `id`.",
    "A `<label>` names only the first field inside it. Later fields in the same label are not reported.",
    "Hidden fields are skipped, and so are file inputs that are visually hidden or opened through a ref. Generated files, tests and stories are excluded.",
  ],
  examples: [
    {
      id: "unlinked-label",
      scenarioId: "label",
      title: "A label beside the field that nothing links to it",
      outcome: "match",
      files: [
        {
          path: "src/phone.tsx",
          source: "export function Phone({ value, onChange }) {\n  return (\n    <div>\n      <label>Phone</label>\n      <input value={value} onChange={onChange} />\n    </div>\n  );\n}",
        },
      ],
      focusPath: "src/phone.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "linked-label",
      scenarioId: "label",
      title: "The label and the field share an id",
      outcome: "no-match",
      files: [
        {
          path: "src/phone.tsx",
          source: "import { useId } from \"react\";\n\nexport function Phone({ value, onChange }) {\n  const id = useId();\n  return (\n    <div>\n      <label htmlFor={id}>Phone</label>\n      <input id={id} value={value} onChange={onChange} />\n    </div>\n  );\n}",
        },
      ],
      focusPath: "src/phone.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "text-beside-slider",
      scenarioId: "slider",
      title: "A slider beside plain text",
      outcome: "match",
      files: [
        {
          path: "src/years.tsx",
          source: "export function Years({ value, onChange }) {\n  return (\n    <div>\n      <span>Years</span>\n      <input type=\"range\" value={value} onChange={onChange} />\n    </div>\n  );\n}",
        },
      ],
      focusPath: "src/years.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "label-around-slider",
      scenarioId: "slider",
      title: "The label holds the text and the slider",
      outcome: "no-match",
      files: [
        {
          path: "src/years.tsx",
          source: "export function Years({ value, onChange }) {\n  return (\n    <label>\n      Years\n      <input type=\"range\" value={value} onChange={onChange} />\n    </label>\n  );\n}",
        },
      ],
      focusPath: "src/years.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
