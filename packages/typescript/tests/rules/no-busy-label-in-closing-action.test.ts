import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-busy-label-in-closing-action.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const FILENAME = "src/components/delete-dialog.tsx";
const dialog = (jsx: string, before = ""): string => `export function ConfirmDialog({
  isPending,
  isPublishing,
  isSaving,
  isEdit,
  hasError,
  canSubmit,
  check,
  mutation,
  items,
  count,
  selected,
  name,
  mode,
  handleDelete,
  handleConfirm,
  handleSave,
  t,
}) {
  ${before}
  return ${jsx};
}`;

ruleTester({ lang: "tsx" }).run("no-busy-label-in-closing-action", rule, {
  valid: [
    {
      name: "inline onClick prevents default close",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={(e) => { e.preventDefault(); handleDelete(); }}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
    },
    {
      name: "Base UI handler cancellation keeps the dialog open",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={(e) => { e.preventBaseUIHandler(); handleDelete(); }}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
    },
    {
      name: "inline expression onClick prevents default close",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={(e) => e.preventDefault()}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
    },
    {
      name: "inline function expression onClick prevents default close",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={function (e) { e.preventDefault(); handleDelete(); }}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
    },
    {
      name: "optional chaining preventDefault skips report",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={(e) => { e?.preventDefault(); handleDelete(); }}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
    },
    {
      name: "local const handler calls preventDefault",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={onConfirm}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
        "const onConfirm = (e) => { e.preventDefault(); handleDelete(); };",
      ),
    },
    {
      name: "local function declaration calls preventDefault",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={onConfirm}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
        "function onConfirm(e) { e.preventDefault(); handleDelete(); }",
      ),
    },
    {
      name: "local useCallback handler calls preventDefault",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={onConfirm}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
        "const onConfirm = useCallback((e) => { e.preventDefault(); handleDelete(); }, [handleDelete]);",
      ),
    },
    {
      name: "inline handler delegates to local helper calling preventDefault",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={(e) => onConfirm(e)}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
        "const onConfirm = (e) => { e.preventDefault(); handleDelete(); };",
      ),
    },
    {
      name: "asChild child button calls preventDefault",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction asChild disabled={isPending}><Button onClick={(e) => { e.preventDefault(); handleDelete(); }}>{isPending ? "Deleting..." : "Delete"}</Button></AlertDialogAction>',
      ),
    },
    {
      name: "regular Button with busy label is allowed",
      filename: FILENAME,
      code: dialog('<Button disabled={isPending} onClick={handleSave}>{isPending ? "Saving..." : "Save"}</Button>'),
    },
    {
      name: "static label on AlertDialogAction is allowed",
      filename: FILENAME,
      code: dialog("<AlertDialogAction disabled={isPending} onClick={handleDelete}>Delete</AlertDialogAction>"),
    },
    {
      name: "different variables in disabled and label are allowed",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={hasError} onClick={handleSave}>{isEdit ? "Update" : "Create"}</AlertDialogAction>',
      ),
    },
    {
      name: "empty-state length check is not treated as a busy flag",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={items.length === 0} onClick={handleSave}>{items.length === 0 ? "Nothing to save" : "Save"}</AlertDialogAction>',
      ),
    },
    {
      name: "zero count comparison is not treated as a busy flag",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={count === 0} onClick={handleSave}>{count === 0 ? "Nothing selected" : "Save"}</AlertDialogAction>',
      ),
    },
    {
      name: "nullish comparison is not treated as a busy flag",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={selected == null} onClick={handleSave}>{selected == null ? "Select item" : "Save"}</AlertDialogAction>',
      ),
    },
    {
      name: "empty string comparison is not treated as a busy flag",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={name === ""} onClick={handleSave}>{name === "" ? "Enter name" : "Save"}</AlertDialogAction>',
      ),
    },
    {
      name: "different string literal comparisons do not match",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={mode === "readonly"} onClick={handleSave}>{mode === "edit" ? "Update" : "Create"}</AlertDialogAction>',
      ),
    },
    {
      name: "shorthand boolean disabled prop is ignored",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled onClick={handleDelete}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
    },
    {
      name: "literal disabled prop is ignored",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={true} onClick={handleDelete}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
    },
    {
      name: "child only switches on empty-state branch of compound disabled",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending || items.length === 0} onClick={handleSave}>{items.length === 0 ? "Nothing to save" : "Save"}</AlertDialogAction>',
      ),
    },
    {
      name: "derived local empty-state boolean does not match",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isEmpty} onClick={handleSave}>{isEmpty ? "Nothing to save" : "Save"}</AlertDialogAction>',
        "const isEmpty = items.length === 0;",
      ),
    },
    {
      name: "conditional prop on child icon does not count as busy label",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={handleDelete}><TrashIcon className={isPending ? "opacity-50" : ""} />Delete</AlertDialogAction>',
      ),
    },
    {
      name: "test files are skipped",
      filename: "src/components/delete-dialog.test.tsx",
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={handleDelete}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
    },
    {
      name: "React.useCallback handler calls preventDefault",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={onConfirm}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
        "const onConfirm = React.useCallback((event: MouseEvent) => { event.preventDefault(); handleDelete(); }, []);",
      ),
    },
    {
      name: "empty-state size check is not treated as a busy flag",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={selected.size === 0} onClick={handleDelete}>{selected.size === 0 ? "Select items" : "Delete"}</AlertDialogAction>',
      ),
    },
    {
      name: "duplicate onClick uses last attribute calling preventDefault",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={handleDelete} onClick={(e) => { e.preventDefault(); handleDelete(); }}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
    },
    {
      name: "generated files are skipped",
      filename: FILENAME,
      code: `// @generated\n${dialog('<AlertDialogAction disabled={isPending} onClick={handleDelete}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>')}`,
    },
  ],
  invalid: [
    {
      name: "reports direct busy identifier shared between disabled and ternary label",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={handleDelete}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports compound disabled with boolean flag and status comparison",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPublishing || check.status === "checking"} onClick={handleConfirm}>{isPublishing ? "Saving..." : check.status === "checking" ? "Checking..." : "Yes, save"}</AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports status string equality shared between disabled and label",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={check.status === "checking"} onClick={handleConfirm}>{check.status === "checking" ? "Checking..." : "Yes, save"}</AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports member expression chain shared between disabled and label",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={mutation.isPending} onClick={handleSave}>{mutation.isPending ? "Saving..." : "Save"}</AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports logical && spinner indicator tied to disabled flag",
      filename: FILENAME,
      code: dialog(
        "<AlertDialogAction disabled={isPending} onClick={handleSave}>{isPending && <Spinner />}Save</AlertDialogAction>",
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports busy ternary nested inside child element",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={handleSave}><span>{isPending ? "Saving..." : "Save"}</span></AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports negated flag shared between disabled and label",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={!canSubmit} onClick={handleSave}>{canSubmit ? "Save" : "Saving..."}</AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports member AlertDialogAction component",
      filename: FILENAME,
      code: dialog(
        '<Dialog.AlertDialogAction disabled={isPending} onClick={handleDelete}>{isPending ? "Deleting..." : "Delete"}</Dialog.AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports local label variable derived from the disabled flag",
      filename: FILENAME,
      code: dialog(
        "<AlertDialogAction disabled={isPending} onClick={handleDelete}>{label}</AlertDialogAction>",
        'const label = isPending ? "Removing..." : "Remove";',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports local derived busy flag matching child ternary",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isBusy} onClick={handleSave}>{isPending ? "Saving..." : "Save"}</AlertDialogAction>',
        "const isBusy = isPending || isSaving;",
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports translation call wrapping busy ternary",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={handleDelete}>{t(isPending ? "deleting" : "delete")}</AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports busy ternary passed through children prop",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={handleDelete} children={isPending ? "Deleting..." : "Delete"} />',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports when local onClick handler does not call preventDefault",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={onConfirm}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
        "const onConfirm = () => { handleDelete(); };",
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports asChild with disabled on wrapped child button",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction asChild><Button disabled={isPending} onClick={handleDelete}>{isPending ? "Deleting..." : "Delete"}</Button></AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports when asChild={false} even if child button calls preventDefault",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction asChild={false} disabled={isPending} onClick={handleDelete}><Button onClick={(e) => { e.preventDefault(); }}>{isPending ? "Deleting..." : "Delete"}</Button></AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports busy ternary inside template literal",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={handleDelete}>{`${isPending ? "Deleting..." : "Delete"}`}</AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports busy ternary inside string concatenation",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={handleDelete}>{(isPending ? "Deleting" : "Delete") + " now"}</AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports when the click only stops propagation",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={(e) => { e.stopPropagation(); handleDelete(); }}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports when preventDefault is only called in a nested function inside onClick",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={isPending} onClick={() => { const inner = (e: MouseEvent) => e.preventDefault(); void inner; handleDelete(); }}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports optional chaining condition shared between disabled and label",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={mutation?.isPending} onClick={handleSave}>{mutation?.isPending ? "Saving..." : "Save"}</AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
    {
      name: "reports when last duplicate disabled attribute matches busy label",
      filename: FILENAME,
      code: dialog(
        '<AlertDialogAction disabled={false} disabled={isPending} onClick={handleDelete}>{isPending ? "Deleting..." : "Delete"}</AlertDialogAction>',
      ),
      errors: [{ messageId: "closingBusyAction" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-busy-label-in-closing-action"])).resolves.toBeGreaterThan(0);
});
