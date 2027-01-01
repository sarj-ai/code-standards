import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-dialog-close-while-saving.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const FILENAME = "src/components/rename-dialog.tsx";
const SAVE = '<Button disabled={isPending || !valid} onClick={save}>{isPending ? "Saving..." : "Save"}</Button>';
const CANCEL = "<Button onClick={() => onOpenChange(false)}>Cancel</Button>";

interface Parts {
  readonly save?: string;
  readonly setup?: string;
  readonly root?: string;
}

const dialog = (control: string, { save = SAVE, setup = "", root = "open={open} onOpenChange={onOpenChange}" }: Parts = {}): string => `
export function RenameDialog({ open, onOpenChange, onClose, isPending, isChecking, valid, save, request }) {
  ${setup}
  return <Dialog ${root}><DialogContent><DialogFooter>${control}${save}</DialogFooter></DialogContent></Dialog>;
}`;

const valid = (name: string, code: string) => ({ name, filename: FILENAME, code });
const invalid = (name: string, code: string, flag = "isPending") => ({
  name,
  filename: FILENAME,
  code,
  errors: [{ messageId: "closesWhileSaving", data: { flag } }],
});
const GUARDED = "open={open} onOpenChange={(next) => { if (!isPending) onOpenChange(next); }}";

ruleTester({ lang: "tsx" }).run("no-dialog-close-while-saving", rule, {
  valid: [
    valid("the Cancel button is disabled while saving", dialog(CANCEL.replace("<Button", "<Button disabled={isPending}"))),
    valid("another disabled condition may already include the save", dialog(CANCEL.replace("<Button", "<Button disabled={locked}"))),
    valid("the rendered close button is disabled", dialog("<DialogClose render={<Button disabled={isPending} />}>Cancel</DialogClose>")),
    valid("the child of a close control is disabled", dialog("<DialogClose asChild><Button disabled={isPending}>Cancel</Button></DialogClose>")),
    valid("Cancel is hidden while saving", dialog(`{!isPending && ${CANCEL}}`)),
    valid("Cancel is replaced while saving", dialog(`{isPending ? null : ${CANCEL}}`)),
    valid("the click aborts the request", dialog("<Button onClick={() => { request.abort(); onOpenChange(false); }}>Cancel</Button>")),
    valid("the click cancels the save", dialog("<Button onClick={() => { cancelSave(); onOpenChange(false); }}>Cancel</Button>")),
    valid("a close control aborts the request", dialog("<DialogClose onClick={() => request.abort()}>Cancel</DialogClose>")),
    valid("the click is ignored while saving", dialog("<Button onClick={() => { if (!isPending) onOpenChange(false); }}>Cancel</Button>")),
    valid("the local handler ignores a close while saving", dialog("<Button onClick={() => change(false)}>Cancel</Button>", {
      setup: "const change = (next) => { if (!next && isPending) return; onOpenChange(next); };",
      root: "open={open} onOpenChange={change}",
    })),
    valid("the memoized handler ignores a close while saving", dialog("<Button onClick={() => change(false)}>Cancel</Button>", {
      setup: "const change = useCallback((next) => { if (!isPending) onOpenChange(next); }, [isPending]);",
      root: "open={open} onOpenChange={change}",
    })),
    valid("the local handler aborts on close", dialog("<DialogClose>Cancel</DialogClose>", {
      setup: "const change = (next) => { if (!next) request.abort(); onOpenChange(next); };",
      root: "open={open} onOpenChange={change}",
    })),
    valid("the dialog ignores its own close control", dialog("<DialogClose>Cancel</DialogClose>", { root: GUARDED })),
    valid("a dialog wrapper holds its own close control", dialog("<DialogClose>Cancel</DialogClose>", {
      root: "busy={isPending} open={open} onOpenChange={onOpenChange}",
    })),
    valid("the dialog stays open while saving", dialog(CANCEL, { root: "open={open || isPending} onOpenChange={onOpenChange}" })),
    valid("read-only work may be abandoned", dialog(CANCEL, { save: SAVE.replace("Saving...", "Checking...") })),
    valid("the label follows another condition", dialog(CANCEL, { save: SAVE.replace("isPending ?", "isChecking ?") })),
    valid("the save button is not disabled by the label's condition", dialog(CANCEL, { save: SAVE.replace("isPending ||", "isChecking ||") })),
    valid("a button that does something else", dialog("<Button onClick={() => setName('')}>Clear</Button>")),
    valid("a button that closes a hint, not the dialog", dialog("<Button onClick={() => setHintOpen(false)}>Hide hint</Button>")),
    valid("props may disable the button", dialog("<Button onClick={() => onOpenChange(false)} {...cancelProps}>Cancel</Button>")),
    valid("the footer's dialog is in another file", `export const Footer = ({ isPending, save }) => <DialogFooter><DialogClose>Cancel</DialogClose>${SAVE}</DialogFooter>;`),
    valid("a nested dialog closes only itself", dialog(`<Dialog><DialogFooter><DialogClose>Back</DialogClose></DialogFooter></Dialog>`)),
    valid("the close control blocks its own click while saving", dialog("<DialogClose onClick={(event) => { if (isPending) event.preventDefault(); }}>Cancel</DialogClose>")),
    valid("the child of a close control has its own busy state", dialog("<DialogClose asChild><Button loading={isPending}>Cancel</Button></DialogClose>")),
    valid("props may disable the child of a close control", dialog("<DialogClose asChild><Button {...cancelProps}>Cancel</Button></DialogClose>")),
    valid("the close control replaces the save button", dialog("", { save: `{done ? <DialogClose>Done</DialogClose> : ${SAVE}}` })),
    valid("the guard reads the value behind the flag's name", dialog("<DialogClose>Cancel</DialogClose>", {
      setup: "const isSaving = mutation.isPending;",
      root: "open={open} onOpenChange={(next) => { if (!mutation?.isPending) onOpenChange(next); }}",
      save: SAVE.replaceAll("isPending", "isSaving"),
    })),
    valid("the guard compares the saving state with !==", dialog("<DialogClose>Cancel</DialogClose>", {
      root: 'open={open} onOpenChange={(next) => { if (status !== "saving") onOpenChange(next); }}',
      save: SAVE.replaceAll("isPending", 'status === "saving"'),
    })),
    valid("Cancel is shown in every state but saving", dialog(`{status !== "saving" && ${CANCEL}}`, {
      save: SAVE.replaceAll("isPending", 'status === "saving"'),
    })),
    valid("props may hold the dialog open", dialog("<DialogClose>Cancel</DialogClose>", { root: "{...dialogProps}" })),
    valid("a hook builds the guarded handler", dialog("<DialogClose>Cancel</DialogClose>", {
      setup: "const change = useGuardedClose(isPending, onOpenChange);",
      root: "open={open} onOpenChange={change}",
    })),
    valid("a disabled fieldset holds the buttons", dialog(`<fieldset disabled={isPending}>${CANCEL}</fieldset>`)),
    valid("a button that closes another part of the dialog", dialog("<Button onClick={() => setShowAdvanced(false)}>Hide advanced</Button>", {
      root: "open={open} onOpenChange={(next) => { setShowAdvanced(false); onOpenChange(next); }}",
    })),
    valid("a button that closes the dialog when its own request succeeds", dialog("<Button onClick={() => remove.mutate(id, { onSuccess: () => onOpenChange(false) })}>Delete</Button>")),
    valid("the click is a function that stops the save", dialog("<DialogClose onClick={abortSave}>Cancel</DialogClose>")),
    valid("a saving condition that refers to itself", dialog(CANCEL.replace("onOpenChange(false)", "other()"), {
      setup: "const busy = busy || isPending; const loop = useCallback(loop, []);",
      root: "open={open} onOpenChange={loop}",
      save: SAVE.replaceAll("isPending", "busy"),
    })),
    { name: "tests are not reported", filename: "src/components/rename-dialog.test.tsx", code: dialog(CANCEL) },
  ],
  invalid: [
    invalid("a Cancel button calls the dialog's callback", dialog(CANCEL)),
    invalid("a close control", dialog("<DialogClose render={<Button />}>Cancel</DialogClose>")),
    invalid("an alert dialog's cancel control", dialog("<AlertDialogCancel>Cancel</AlertDialogCancel>").replaceAll(/<(\/?)Dialog(?=[ >F])/gu, "<$1AlertDialog")),
    invalid("the Cancel button goes around the dialog's guard", dialog("<Button onClick={() => onClose()}>Cancel</Button>", {
      root: "open={open} onOpenChange={(next) => { if (!next && !isPending) onClose(); }}",
    })),
    invalid("the Cancel button passes the callback itself", dialog("<Button onClick={onClose}>Cancel</Button>", {
      root: "open={open} onOpenChange={(next) => { if (!next) onClose(); }}",
    })),
    invalid("the click also resets the form", dialog("<Button onClick={() => { onOpenChange(false); form.reset(); }}>Cancel</Button>")),
    invalid("the dialog callback forwards its value and clears an error", dialog(CANCEL, {
      root: "open={open} onOpenChange={(next) => { onOpenChange(next); if (!next) setError(null); }}",
    })),
    invalid("the click runs a local handler", dialog("<Button onClick={leave}>Cancel</Button>", {
      setup: "const leave = () => { setName(''); onOpenChange(false); };",
    })),
    invalid("the save button is in a form", dialog(CANCEL, {
      save: '<Button type="submit" disabled={mutation.isPending}>{mutation.isPending ? "Saving..." : "Save"}</Button>',
    }), "mutation.isPending"),
    invalid("the click is the dialog callback", dialog("<Button onClick={onClose}>Cancel</Button>", { root: "open={open} onOpenChange={onClose}" })),
    invalid("the click calls a local function", dialog("<Button onClick={() => handleCancel()}>Cancel</Button>", {
      setup: "const handleCancel = () => { onOpenChange(false); };",
    })),
    invalid("a setter that names a cancel dialog", dialog("<DialogClose>Keep</DialogClose>", { root: "open={cancelOpen} onOpenChange={setCancelOpen}" })),
    invalid("an onCancel prop closes the dialog", dialog("<Button onClick={leave}>Cancel</Button>", {
      setup: "const leave = () => { setName(''); onCancel(); };",
      root: "open={open} onOpenChange={leave}",
    })),
    invalid("one control is reported once", dialog("<DialogClose asChild><Button onClick={() => onOpenChange(false)}>Cancel</Button></DialogClose>")),
    invalid("a saving state is compared", dialog(CANCEL, { save: SAVE.replaceAll("isPending", 'state === "saving"') }), 'state === "saving"'),
    invalid("the saving label counts items", dialog(CANCEL, { save: SAVE.replace('"Saving..."', "`Saving ${count} items...`") })),
    invalid("the saving label comes second", dialog(CANCEL, { save: SAVE.replace('isPending ? "Saving..." : "Save"', '!isPending ? "Save" : "Saving..."') })),
    invalid("the saving label has no alternative", dialog(CANCEL, { save: SAVE.replace('isPending ? "Saving..." : "Save"', 'isPending && "Saving..."') })),
    invalid("two saving labels", dialog(CANCEL, { save: SAVE.replace('"Saving..."', '(isNew ? "Creating..." : "Saving...")') })),
    invalid("a label component shows the save", dialog(CANCEL, {
      save: '<Button disabled={isPending} onClick={save}><BusyLabel busy={isPending} busyLabel={<Spinner label="Updating..." />}>Update</BusyLabel></Button>',
    })),
    invalid("the saving label is next to a spinner", dialog(CANCEL, { save: SAVE.replace('"Saving..."', "<><Spinner /> Saving...</>") })),
    invalid("the disabled condition has a name", dialog(CANCEL, { setup: "const blocked = isPending || !valid;", save: SAVE.replace("isPending || !valid", "blocked") })),
    invalid("the save button is a local component", `${dialog(CANCEL, { save: "<SaveButton saving={isPending} />" })}
function SaveButton({ saving }) {
  return <Button type="submit" disabled={saving}>{saving ? "Saving..." : "Save"}</Button>;
}`),
    invalid("the saving label is a default parameter", `export function EditDialog({ onOpenChange, isPending, savingLabel = "Saving...", save }) {
  return <Dialog onOpenChange={onOpenChange}><DialogFooter>${CANCEL}<Button disabled={isPending} onClick={save}>{isPending ? savingLabel : "Save"}</Button></DialogFooter></Dialog>;
}`),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-dialog-close-while-saving"])).resolves.toBeGreaterThan(0);
});
