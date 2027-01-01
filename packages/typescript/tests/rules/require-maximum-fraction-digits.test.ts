import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-maximum-fraction-digits.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const open = (digits: string) => ({ messageId: "openMaximum", data: { digits } });

ruleTester({ lang: "tsx" }).run("require-maximum-fraction-digits", rule, withDefaults({ filename: "src/total.tsx" }, {
  valid: [
    { name: "both limits", code: "total.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });" },
    { name: "limited by significant digits", code: "total.toLocaleString('en-US', { minimumFractionDigits: 2, maximumSignificantDigits: 4 });" },
    { name: "styles with a lower default", code: "new Intl.NumberFormat('en-US', { style: 'currency', currency: 'SAR', minimumFractionDigits: 2 }); share.toLocaleString('en-US', { style: 'percent', minimumFractionDigits: 1 });" },
    { name: "a style chosen at run time", code: "new Intl.NumberFormat('en-US', { style, minimumFractionDigits: 2 });" },
    { name: "a minimum that is the maximum too", code: "rate.toLocaleString('en-US', { minimumFractionDigits: 4 }); rate.toLocaleString('en-US', { minimumFractionDigits: 3 });" },
    { name: "no minimum", code: "total.toLocaleString('en-US', { minimumFractionDigits: 0 }); total.toLocaleString('en-US'); total.toLocaleString('en-US', {});" },
    { name: "a minimum chosen at run time", code: "total.toLocaleString('en-US', { minimumFractionDigits: digits });" },
    { name: "options from elsewhere", code: "total.toLocaleString('en-US', { ...LIMITS, minimumFractionDigits: 2 }); total.toLocaleString('en-US', { [limit]: 2, minimumFractionDigits: 2 });" },
    { name: "a maximum added later", code: "const options = { minimumFractionDigits: 2 }; options.maximumFractionDigits = 2; total.toLocaleString('en-US', options);" },
    { name: "a maximum added through another name", code: "const base = { minimumFractionDigits: 2 }; const options = base; base.maximumFractionDigits = 2; total.toLocaleString('en-US', options);" },
    { name: "options that format nothing here", code: "const options = { minimumFractionDigits: 2 }; save(options);" },
    { name: "a local Intl", code: "import { Intl } from './intl'; new Intl.NumberFormat('en-US', { minimumFractionDigits: 2 });" },
    { name: "test file", filename: "src/total.test.tsx", code: "total.toLocaleString('en-US', { minimumFractionDigits: 2 });" },
  ],
  invalid: [
    { name: "toLocaleString", code: "const view = <b>{total.toLocaleString('en-US', { minimumFractionDigits: 2 })}</b>;", errors: [open("2")] },
    { name: "optional call without a locale", code: "total?.toLocaleString(undefined, { minimumFractionDigits: 1 });", errors: [open("1")] },
    { name: "formatter", code: "const AMOUNT = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, style: 'decimal' }); Intl.NumberFormat('en-US', { style: 'unit', unit: 'liter', minimumFractionDigits: 1 });", errors: [open("2"), open("1")] },
    { name: "constant minimum", code: "const CENTS = 2; total.toLocaleString('en-US', { minimumFractionDigits: CENTS });", errors: [open("2")] },
    { name: "constant options, reported once", code: "const OPTIONS = { minimumFractionDigits: 2 } as const; const text = [fee.toLocaleString('en-US', OPTIONS), vat.toLocaleString('en-US', OPTIONS)];", errors: [open("2")] },
    { name: "server code", filename: "/srv/api/total.ts", code: "const text = total.toLocaleString('en-US', { minimumFractionDigits: 2 });", errors: [open("2")] },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-maximum-fraction-digits"])).resolves.toBeGreaterThan(0);
});
