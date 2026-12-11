/** @fileoverview no-browser-blocking-dialogs — the documentation and executable examples of `@sarj/no-browser-blocking-dialogs`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_BROWSER_BLOCKING_DIALOGS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Disallow blocking browser window.alert, window.confirm, and window.prompt dialogs.",
  rationale:
    "`alert`, `confirm`, and `prompt` synchronously block the browser main thread, ignore application styling and localization, and break accessible keyboard and screen-reader dialog flows.",
  remediation:
    "Replace the blocking browser dialog with an accessible `AlertDialog` or modal confirmation flow.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Flags global `alert()`, `confirm()`, and `prompt()` calls as well as calls on `window`, `globalThis`, and `self` when those identifiers are not locally shadowed.",
    "Test files and locally declared or imported helpers with the same name are ignored.",
  ],
  examples: [
    {
      id: "accessible-dialog-handler",
      title: "Open an accessible confirmation dialog",
      outcome: "no-match",
      files: [{
        path: "src/delete-button.tsx",
        source: "export function DeleteButton({ onRequestDelete }: { onRequestDelete: () => void }) {\n  return <button type=\"button\" onClick={onRequestDelete}>Delete</button>;\n}\n",
      }],
      focusPath: "src/delete-button.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "window-confirm-call",
      title: "Call window.confirm before deleting",
      outcome: "match",
      files: [{
        path: "src/delete-button.tsx",
        source: "export function DeleteButton({ onDelete }: { onDelete: () => void }) {\n  return <button type=\"button\" onClick={() => { if (window.confirm(\"Delete item?\")) onDelete(); }}>Delete</button>;\n}\n",
      }],
      focusPath: "src/delete-button.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
