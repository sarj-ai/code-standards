import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-dialog-accessible-name.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("require-dialog-accessible-name", rule, {
  valid: [
    {
      name: "accepts dialog with aria-label",
      code: '<div role="dialog" aria-label="Settings"><p>Body</p></div>',
    },
    {
      name: "accepts dialog with aria-labelledby",
      code: '<div role="dialog" aria-labelledby="dlg-title"><h2 id="dlg-title">Settings</h2></div>',
    },
    {
      name: "accepts alertdialog with aria-label",
      code: '<div role="alertdialog" aria-label="Delete item"><p>Confirm</p></div>',
    },
    {
      name: "accepts native dialog with aria-labelledby",
      code: '<dialog aria-labelledby="t"><h2 id="t">Modal</h2></dialog>',
    },
    {
      name: "accepts native dialog with title",
      code: '<dialog title="Quick search"><input /></dialog>',
    },
    {
      name: "accepts dialog with dynamic aria-label",
      code: '<div role="dialog" aria-label={label} />',
    },
    {
      name: "accepts dialog with prop spread",
      code: '<div {...props} role="dialog" />',
    },
    {
      name: "ignores custom PascalCase dialog primitives",
      code: '<><DialogPopup role="alertdialog"><p>Context named</p></DialogPopup><Dialog.Popup role="alertdialog"><p>Context named</p></Dialog.Popup></>',
    },
    {
      name: "ignores aria-hidden dialogs and dialogs inside hidden ancestors",
      code: '<><div role="dialog" aria-hidden="true" /><div aria-hidden="true"><div role="dialog" /></div></>',
    },
    {
      name: "ignores native dialog with explicit non-dialog role",
      code: '<dialog role="presentation" />',
    },
    {
      name: "ignores test and story files",
      code: '<div role="dialog" />',
      filename: "src/modal.test.tsx",
    },
    {
      name: "ignores story files",
      code: '<div role="dialog" />',
      filename: "src/modal.stories.tsx",
    },
  ],
  invalid: [
    {
      name: "reports div with role=dialog and no accessible name",
      code: '<div aria-modal="true" role="dialog"><h2>Settings</h2></div>',
      errors: [{ messageId: "missingDialogName", data: { surface: 'role="dialog"' } }],
    },
    {
      name: "reports div with role=alertdialog and no accessible name",
      code: '<div aria-modal="true" role="alertdialog"><p>Delete?</p></div>',
      errors: [{ messageId: "missingDialogName", data: { surface: 'role="alertdialog"' } }],
    },
    {
      name: "reports native dialog without accessible name",
      code: '<dialog aria-modal="true"><p>Modal</p></dialog>',
      errors: [{ messageId: "missingDialogName", data: { surface: "<dialog>" } }],
    },
    {
      name: "reports Framer Motion dialog containers",
      code: '<><motion.div role="dialog"><p>Animated</p></motion.div><m.dialog><p>Animated</p></m.dialog></>',
      errors: [
        { messageId: "missingDialogName", data: { surface: 'role="dialog"' } },
        { messageId: "missingDialogName", data: { surface: "<dialog>" } },
      ],
    },
    {
      name: "reports dialog with blank aria-label",
      code: '<div role="dialog" aria-label="   "><p>Blank</p></div>',
      errors: [{ messageId: "missingDialogName", data: { surface: 'role="dialog"' } }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-dialog-accessible-name"])).resolves.toBeGreaterThan(0);
});
