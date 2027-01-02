import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-widget-accessible-name.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("require-widget-accessible-name", rule, {
  valid: [
    {
      name: "accepts progressbar with aria-label",
      code: `<div role="progressbar" aria-label="Upload progress" aria-valuenow={50} />`,
    },
    {
      name: "accepts progressbar with aria-labelledby",
      code: `<div role="progressbar" aria-labelledby="upload-heading" aria-valuenow={50} />`,
    },
    {
      name: "accepts listbox with aria-label",
      code: `<ul role="listbox" aria-label="Countries"><li role="option">SA</li></ul>`,
    },
    {
      name: "accepts slider with aria-label",
      code: `<div role="slider" aria-label="Volume" aria-valuenow={75} />`,
    },
    {
      name: "accepts meter with title",
      code: `<div role="meter" title="Disk usage" aria-valuenow={40} />`,
    },
    {
      name: "accepts native <progress> with aria-label",
      code: `<progress aria-label="Step progress" max={100} value={40} />`,
    },
    {
      name: "accepts native <progress> wrapped in <label>",
      code: `<label>Upload <progress max={100} value={40} /></label>`,
    },
    {
      name: "accepts native <meter> with id for label htmlFor association",
      code: `<meter id="cpu-meter" value={0.6} />`,
    },
    {
      name: "skips custom PascalCase widget primitives",
      code: `<ProgressBar role="progressbar" value={50} />`,
    },
    {
      name: "skips elements with prop spreads",
      code: `<div role="listbox" {...props} />`,
    },
    {
      name: "skips aria-hidden progressbar",
      code: `<div role="progressbar" aria-hidden="true" aria-valuenow={50} />`,
    },
    {
      name: "skips native <select> with role='listbox' (owned by require-field-accessible-name)",
      code: `<select role="listbox"><option>A</option></select>`,
    },
  ],
  invalid: [
    {
      name: "reports unnamed role='progressbar'",
      code: `<div role="progressbar" aria-valuenow={50} />`,
      errors: [{ messageId: "missingWidgetName", data: { surface: 'role="progressbar"' } }],
    },
    {
      name: "reports unnamed role='meter'",
      code: `<div role="meter" aria-valuenow={50} />`,
      errors: [{ messageId: "missingWidgetName", data: { surface: 'role="meter"' } }],
    },
    {
      name: "reports unnamed role='listbox'",
      code: `<ul role="listbox"><li role="option">One</li></ul>`,
      errors: [{ messageId: "missingWidgetName", data: { surface: 'role="listbox"' } }],
    },
    {
      name: "reports unnamed Framer Motion <motion.ul role='listbox'>",
      code: `<motion.ul role="listbox"><li role="option">One</li></motion.ul>`,
      errors: [{ messageId: "missingWidgetName", data: { surface: 'role="listbox"' } }],
    },
    {
      name: "reports unnamed role='slider'",
      code: `<div role="slider" aria-valuenow={50} />`,
      errors: [{ messageId: "missingWidgetName", data: { surface: 'role="slider"' } }],
    },
    {
      name: "reports unnamed native <progress>",
      code: `<progress max={100} value={40} />`,
      errors: [{ messageId: "missingWidgetName", data: { surface: "<progress>" } }],
    },
    {
      name: "reports unnamed native <meter>",
      code: `<meter value={0.6} />`,
      errors: [{ messageId: "missingWidgetName", data: { surface: "<meter>" } }],
    },
    {
      name: "reports empty aria-label on role='progressbar'",
      code: `<div role="progressbar" aria-label="   " aria-valuenow={50} />`,
      errors: [{ messageId: "missingWidgetName", data: { surface: 'role="progressbar"' } }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-widget-accessible-name"])).resolves.toBeGreaterThan(0);
});
