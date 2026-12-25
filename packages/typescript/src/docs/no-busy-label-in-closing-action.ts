/** @fileoverview no-busy-label-in-closing-action — the documentation and executable examples of `@sarj/no-busy-label-in-closing-action`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_BUSY_LABEL_IN_CLOSING_ACTION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Prevent default close or use a regular button when an `AlertDialogAction` renders a busy state.",
  rationale:
    "`AlertDialogAction` closes its dialog immediately on click. When an `AlertDialogAction` disables itself on a pending or busy condition and switches its label or indicator on that same condition, the busy state never becomes visible and the dialog dismisses before the async work settles, hiding errors from the user.",
  remediation:
    "Replace `AlertDialogAction` with a regular `Button` inside `AlertDialogFooter`, close the dialog once the async work succeeds, and ignore `onOpenChange` while it runs. To keep the action, cancel its close in `onClick`: Radix honors `event.preventDefault()`, while Base UI ignores it and needs `event.preventBaseUIHandler()`. There is no autofix because dialog close timing and error presentation belong to the component.",
  category: "correctness",
  requiresTypeInformation: false,
  autofix: "none",
  limitations: [
    "Matches JSX elements named `AlertDialogAction` or `*.AlertDialogAction` without checking the import source, so custom wrappers using a different name are not inspected.",
    "Skips a handler that calls either cancel method without checking the dialog library, so `event.preventDefault()` on a Base UI action is not reported even though the dialog still closes.",
    "Does not read the dialog or the wrapper, so it also reports an action whose dialog stays open, such as `open={isOpen || isPending}` or an `AlertDialogAction` wrapper that renders a plain button.",
    "Skips the element when an inline `onClick` handler, a single-definition local handler, a `useCallback` wrapper, or an `asChild` child button calls `.preventDefault()` or `.preventBaseUIHandler()`. Imported handlers or props that call them elsewhere cannot be verified locally.",
    "Ignores static `disabled` values, `.length`/`.size` checks, and comparisons to `null`, `undefined`, `0`, or empty strings so empty-state labels are not reported.",
    "Requires `disabled` and a conditional or logical (`&&`) child expression to share a boolean flag or compare the same path against the same non-empty string literal.",
  ],
  examples: [
    {
      id: "button-stays-open-while-busy",
      title: "Use a regular button so the busy label and errors stay visible",
      outcome: "no-match",
      files: [
        {
          path: "delete-dialog.tsx",
          source: `import { Button } from "@/components/ui/button";

export function DeleteAction({ isPending, onDelete }: { isPending: boolean; onDelete: () => void }) {
  return (
    <Button disabled={isPending} onClick={onDelete}>
      {isPending ? "Deleting..." : "Delete"}
    </Button>
  );
}
`,
        },
      ],
      focusPath: "delete-dialog.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "closes-before-busy-label-shows",
      title: "Dialog closes on click before the busy label can appear",
      outcome: "match",
      files: [
        {
          path: "delete-dialog.tsx",
          source: `import { AlertDialogAction } from "@/components/ui/alert-dialog";

export function DeleteAction({ isPending, onDelete }: { isPending: boolean; onDelete: () => void }) {
  return (
    <AlertDialogAction disabled={isPending} onClick={onDelete}>
      {isPending ? "Deleting..." : "Delete"}
    </AlertDialogAction>
  );
}
`,
        },
      ],
      focusPath: "delete-dialog.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
