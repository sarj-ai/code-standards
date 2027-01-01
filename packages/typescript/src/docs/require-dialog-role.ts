/** @fileoverview require-dialog-role — the documentation and executable examples of `@sarj/require-dialog-role`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_DIALOG_ROLE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Require a panel on a full-screen backdrop to say that it is a dialog.",
  rationale:
    "A panel on a full-screen backdrop looks like a dialog, but to a screen reader it is only more text at some place in the page. Nothing announces it, and Tab can still walk through the covered page behind it.",
  remediation:
    "Use the project's Dialog, AlertDialog or Sheet. It brings the role, the name, the focus and the Escape key. Inside a drawn phone or another frame, pass that frame as the container of its portal. Without such a component, put `role=\"dialog\"`, `aria-modal` and a name on the panel, move the focus into it, keep it there, and close it with Escape. The role alone is worse than nothing, because it says that the page is blocked while Tab still reaches it.",
  category: "correctness",
  limitations: [
    "The backdrop is a native or `motion` element that always has the Tailwind classes `inset-0` and `fixed` or `absolute`. Literals, templates, `cn()` and constants above it in the file are read. Other CSS and classes from another file are not.",
    "Three shapes are known: a backdrop around a panel that stops the click, or whose handler compares `target` with `currentTarget`; a full-screen container with an empty backdrop and a panel after it; and an empty backdrop and a panel in one fragment. The empty backdrop can be a shared Button. In a fragment the backdrop must be tinted, and both must depend on the same condition. In a container the backdrop may not have a condition that the panel lacks. A backdrop that a class hides is read as always there. Neither part may be hidden or a part of the page at some screen width.",
    "An `absolute` backdrop must be tinted. Whether it covers the page or only a card is not known, so a card that opens over a tinted layer is reported.",
    "The backdrop must close on a click: by a name with close, dismiss, cancel or hide, by `onToggle`, by a setter that gets `false`, nothing or the opposite, or by the same handler as something in the panel. A full-screen view without that is not reported, although it can be a dialog.",
    "The rule stays silent when the panel, something around it, or a component of the same file that it uses has the role `dialog`, `alertdialog`, `menu` or `listbox`, a computed role, `aria-modal`, `popover` or `<dialog>`. It is also silent for a spread on the backdrop or the panel, inside `asChild`, a `render` prop or a component with Dialog in its name, around a component with Dialog in its name from another file, when the panel has a role such as `status`, `tooltip` or `tree`, and when the panel is another component or only a picture.",
    "It does not check the name, the focus or the Escape key, so a panel with only the role passes.",
    "A role that an imported component inside the panel, a ref, a hook or a spread deeper in the panel sets is not seen, and neither is a focus trap. A menu on a dark backdrop without its role is reported too.",
    "Generated files, tests and stories are excluded.",
  ],
  examples: [
    {
      id: "silent-panel",
      scenarioId: "confirm",
      title: "Nothing says that the panel is a dialog",
      outcome: "match",
      files: [
        {
          path: "src/remove-person.tsx",
          source: "export function RemovePerson({ onClose, onRemove }) {\n  return (\n    <div className=\"fixed inset-0 grid place-items-center bg-black/50\" onClick={onClose}>\n      <div className=\"rounded-xl bg-white p-5\" onClick={(event) => event.stopPropagation()}>\n        <h2>Remove this person?</h2>\n        <button onClick={onRemove}>Remove</button>\n      </div>\n    </div>\n  );\n}",
        },
      ],
      focusPath: "src/remove-person.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "library-dialog",
      scenarioId: "confirm",
      title: "The shared dialog brings the role, the name and the focus",
      outcome: "no-match",
      files: [
        {
          path: "src/remove-person.tsx",
          source: "import { AlertDialog, AlertDialogContent, AlertDialogTitle } from \"@/components/ui/alert-dialog\";\n\nexport function RemovePerson({ onClose, onRemove }) {\n  return (\n    <AlertDialog open onOpenChange={onClose}>\n      <AlertDialogContent>\n        <AlertDialogTitle>Remove this person?</AlertDialogTitle>\n        <button onClick={onRemove}>Remove</button>\n      </AlertDialogContent>\n    </AlertDialog>\n  );\n}",
        },
      ],
      focusPath: "src/remove-person.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
