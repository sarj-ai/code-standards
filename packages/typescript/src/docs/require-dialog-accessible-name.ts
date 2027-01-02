/** @fileoverview require-dialog-accessible-name — the documentation and executable examples of `@sarj/require-dialog-accessible-name`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_DIALOG_ACCESSIBLE_NAME_DOCUMENTATION = {
  defaultLevel: "warning",
  summary:
    "Require dialog and alertdialog elements to expose an accessible name via aria-label or aria-labelledby.",
  rationale:
    "WAI-ARIA 1.2 and the ARIA Authoring Practices Guide require every `dialog` and `alertdialog` container (including native `<dialog>` elements) to carry an accessible name. Without `aria-labelledby` or `aria-label`, assistive technologies announce only a generic dialog role when focus enters the modal or drawer, hiding its purpose from keyboard and screen-reader users.",
  remediation:
    "Link the dialog container to its visible heading with `aria-labelledby` (preferred when a heading is rendered inside the dialog) or provide a concise `aria-label` when no visible title exists.",
  category: "correctness",
  requiresTypeInformation: false,
  autofix: "none",
  limitations: [
    "Checks intrinsic HTML elements (and Framer Motion `motion.*` / `m.*` counterparts) that declare `role=\"dialog\"`, `role=\"alertdialog\"`, or use the native `<dialog>` tag.",
    "Skips custom PascalCase dialog primitives (which often wire `aria-labelledby` via context from a child title component), elements with JSX prop spreads, hidden elements, and elements with `aria-label`, `aria-labelledby`, or `title`.",
    "No autofix is provided because choosing the dialog's accessible title or linking an existing heading `id` requires author intent.",
  ],
  references: [
    "https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/",
    "https://www.w3.org/WAI/ARIA/apg/patterns/alertdialog/",
  ],
  examples: [
    {
      id: "dialog-with-aria-labelledby",
      scenarioId: "modal-dialog",
      title: "Name a modal dialog via aria-labelledby",
      outcome: "no-match",
      files: [
        {
          path: "src/confirm-modal.tsx",
          source:
            'export function ConfirmModal() {\n  return (\n    <div aria-labelledby="confirm-title" aria-modal="true" role="dialog">\n      <h2 id="confirm-title">Confirm action</h2>\n    </div>\n  );\n}\n',
        },
      ],
      focusPath: "src/confirm-modal.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "dialog-missing-accessible-name",
      scenarioId: "modal-dialog",
      title: "Report a modal dialog without aria-label or aria-labelledby",
      outcome: "match",
      files: [
        {
          path: "src/confirm-modal.tsx",
          source:
            'export function ConfirmModal() {\n  return (\n    <div aria-modal="true" role="dialog">\n      <h2>Confirm action</h2>\n    </div>\n  );\n}\n',
        },
      ],
      focusPath: "src/confirm-modal.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "native-dialog-with-aria-label",
      scenarioId: "native-dialog",
      title: "Name a native <dialog> with aria-label",
      outcome: "no-match",
      files: [
        {
          path: "src/command-dialog.tsx",
          source:
            'export function CommandDialog() {\n  return (\n    <dialog aria-label="Quick search">\n      <input type="search" />\n    </dialog>\n  );\n}\n',
        },
      ],
      focusPath: "src/command-dialog.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "native-dialog-missing-name",
      scenarioId: "native-dialog",
      title: "Report a native <dialog> without an accessible name",
      outcome: "match",
      files: [
        {
          path: "src/command-dialog.tsx",
          source:
            'export function CommandDialog() {\n  return (\n    <dialog>\n      <input type="search" />\n    </dialog>\n  );\n}\n',
        },
      ],
      focusPath: "src/command-dialog.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-primitive-component-and-spread",
      title: "Skip custom dialog primitives and elements with prop spreads",
      outcome: "no-match",
      files: [
        {
          path: "src/dialog-wrapper.tsx",
          source:
            'export function DialogWrapper(props: React.HTMLAttributes<HTMLDivElement>) {\n  return (\n    <div {...props} role="dialog">\n      <p>Forwarded attributes may supply aria-labelledby.</p>\n    </div>\n  );\n}\n',
        },
      ],
      focusPath: "src/dialog-wrapper.tsx",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
