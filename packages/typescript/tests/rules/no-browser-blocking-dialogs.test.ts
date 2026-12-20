import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-browser-blocking-dialogs.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noBrowserBlockingDialogs" }];

ruleTester().run("no-browser-blocking-dialogs", rule, {
  valid: [
    { name: "custom dialog method", code: "dialog.confirm('Delete?');" },
    { name: "locally imported confirm helper", code: "import { confirm } from './dialog'; confirm('Delete?');" },
    { name: "local function parameter named alert", code: "function notify(alert: (msg: string) => void) { alert('Saved'); }" },
    { name: "shadowed window object", code: "function run(window: { confirm: (m: string) => boolean }) { return window.confirm('ok'); }" },
    { name: "test file", filename: "src/users-table.test.tsx", code: "window.confirm('Delete?');" },
  ],
  invalid: [
    { name: "window.confirm", code: "if (window.confirm('Delete?')) remove();", errors: flagged },
    { name: "window.alert", code: "window.alert('Saved');", errors: flagged },
    { name: "window.prompt", code: "const name = window.prompt('Name');", errors: flagged },
    { name: "optional window.confirm", code: "window?.confirm('Delete?');", errors: flagged },
    { name: "globalThis.alert", code: "globalThis.alert('Oops');", errors: flagged },
    { name: "self.prompt", code: "self.prompt('Value');", errors: flagged },
    { name: "bare global confirm", code: "if (confirm('Delete?')) remove();", errors: flagged },
    { name: "bare global alert", code: "alert('Done');", errors: flagged },
    { name: "bare global prompt", code: "prompt('Enter key');", errors: flagged },
    { name: "nested globalThis.window.alert", code: "globalThis.window.alert('Oops');", errors: flagged },
    { name: "nested window['self']['confirm']", code: "window['self']['confirm']('Delete?');", errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-browser-blocking-dialogs"])).resolves.toBeGreaterThan(0);
});
