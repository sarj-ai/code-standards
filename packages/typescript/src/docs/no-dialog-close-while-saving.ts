/** @fileoverview no-dialog-close-while-saving — the documentation and executable examples of `@sarj/no-dialog-close-while-saving`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_DIALOG_CLOSE_WHILE_SAVING_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Disable a dialog's Cancel button while the dialog saves.",
  rationale:
    "The save button of a dialog disables itself and shows `Saving...`, but the Cancel button next to it still works. Pressing it closes the dialog while the request goes on. The user believes the change was cancelled although it may be saved, and if the save fails, the dialog and the typed values are gone.",
  remediation:
    "Disable the Cancel control on the condition that disables the save button, and ignore `onOpenChange` while it is true so that Escape and a click outside wait as well. If closing should stop the save, abort the request in the control's click handler.",
  category: "correctness",
  requiresTypeInformation: false,
  autofix: "none",
  limitations: [
    "Reads a `DialogFooter`, `AlertDialogFooter`, `SheetFooter` or `DrawerFooter` inside its dialog in the same file. A footer in its own component is not checked.",
    "Cannot see a parent component. When `onOpenChange` is a prop and the parent already ignores it during the save, or when its `onCancel` aborts the request, the control is still reported.",
    "Recognizes a save by an English label such as `Saving...` or `Creating...` that the button shows on the condition that disables it. Translated labels, labels kept in a variable, a spinner without text and conditions such as `!canSave` are not recognized.",
    "Recognizes Cancel by the library's close control, or by a `Button` whose click handler makes the call that the dialog's `onOpenChange` makes. A close that sets a selected item to `null` is not recognized.",
    "Does not take an `AlertDialogAction` as the save button, because that closes the dialog itself; `no-busy-label-in-closing-action` reports it.",
    "A guard that reads something else, such as a ref, is not recognized. A button that closes the dialog after awaiting its own request is reported like Cancel.",
    "Accepts a control with any `disabled` value or with spread props, and a dialog, handler or condition that reads the saving condition, without proving that it blocks the close. A call whose name contains `abort` or `cancel` counts as stopping the save, except `onCancel` and setters.",
    "Reports a close control and a save button that separate `&&` conditions never show at the same time. The two branches of one `?:` are understood.",
    "Does not report Escape, a click outside or the corner close button, which depend on the dialog component.",
  ],
  examples: [
    {
      id: "cancel-waits-for-the-save",
      title: "Cancel waits until the save has ended",
      outcome: "no-match",
      files: [
        {
          path: "rename-dialog.tsx",
          source: `export function RenameDialog({ open, setOpen, isPending, save }: RenameDialogProps) {
  return (
    <Dialog open={open} onOpenChange={(next) => { if (!isPending) setOpen(next); }}>
      <DialogContent>
        <NameField />
        <DialogFooter>
          <Button disabled={isPending} onClick={() => setOpen(false)}>Cancel</Button>
          <Button disabled={isPending} onClick={save}>{isPending ? "Saving..." : "Save"}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
`,
        },
      ],
      focusPath: "rename-dialog.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "cancel-closes-during-the-save",
      title: "Cancel closes the dialog while the save is running",
      outcome: "match",
      files: [
        {
          path: "rename-dialog.tsx",
          source: `export function RenameDialog({ open, setOpen, isPending, save }: RenameDialogProps) {
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent>
        <NameField />
        <DialogFooter>
          <Button onClick={() => setOpen(false)}>Cancel</Button>
          <Button disabled={isPending} onClick={save}>{isPending ? "Saving..." : "Save"}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
`,
        },
      ],
      focusPath: "rename-dialog.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
