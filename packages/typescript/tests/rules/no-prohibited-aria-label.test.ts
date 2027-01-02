import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-prohibited-aria-label.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("no-prohibited-aria-label", rule, {
  valid: [
    {
      name: "accepts div with explicit status role",
      code: '<div role="status" aria-busy="true" aria-label="Loading versions" />',
    },
    {
      name: "accepts span with explicit img role",
      code: '<span role="img" aria-label="Edited" className="size-2 rounded-full" />',
    },
    {
      name: "accepts paragraph with explicit note role",
      code: '<p role="note" aria-label="Latest update">Updated today</p>',
    },
    {
      name: "accepts div with dynamic role expression",
      code: '<div role={role} aria-label="Dynamic region" />',
    },
    {
      name: "accepts div with spread props that may supply a role",
      code: '<div {...props} aria-label="Forwarded" />',
    },
    {
      name: "accepts semantic elements that permit author naming",
      code: '<section aria-label="Summary"><nav aria-labelledby="nav-title"><button type="button" aria-label="Close" /><output aria-label="Loading" /></nav></section>',
    },
    {
      name: "ignores custom PascalCase components",
      code: '<Badge aria-label="Status">Active</Badge>',
    },
    {
      name: "ignores empty or nullish aria-label values",
      code: '<><div aria-label="" /><span aria-label={undefined} /><p aria-labelledby={null} /></>',
    },
    {
      name: "does not duplicate explicit presentation role checked by jsx-a11y",
      code: '<div role="presentation" aria-label="Ignored by this rule" />',
    },
  ],
  invalid: [
    {
      name: "reports aria-label on div without role",
      code: '<div aria-busy="true" aria-label="Loading report options" />',
      errors: [{ messageId: "prohibitedAriaLabel", data: { attribute: "aria-label", tag: "div" } }],
    },
    {
      name: "reports aria-label on span without role",
      code: '<span aria-label="Not applicable">—</span>',
      errors: [{ messageId: "prohibitedAriaLabel", data: { attribute: "aria-label", tag: "span" } }],
    },
    {
      name: "reports aria-label on paragraph without role",
      code: '<p aria-label="In progress">...</p>',
      errors: [{ messageId: "prohibitedAriaLabel", data: { attribute: "aria-label", tag: "p" } }],
    },
    {
      name: "reports aria-labelledby on code and paragraph elements",
      code: '<><code aria-labelledby={id}>abc</code><p aria-labelledby="heading-id">text</p></>',
      errors: [
        { messageId: "prohibitedAriaLabel", data: { attribute: "aria-labelledby", tag: "code" } },
        { messageId: "prohibitedAriaLabel", data: { attribute: "aria-labelledby", tag: "p" } },
      ],
    },
    {
      name: "reports aria-label on time element",
      code: '<time aria-label="Call duration">01:23</time>',
      errors: [{ messageId: "prohibitedAriaLabel", data: { attribute: "aria-label", tag: "time" } }],
    },
    {
      name: "reports aria-label on Framer Motion generic wrappers",
      code: '<><motion.div aria-label="Loading" /><m.span aria-labelledby="lbl" /></>',
      errors: [
        { messageId: "prohibitedAriaLabel", data: { attribute: "aria-label", tag: "div" } },
        { messageId: "prohibitedAriaLabel", data: { attribute: "aria-labelledby", tag: "span" } },
      ],
    },
    {
      name: "reports dynamic aria-label expression on div",
      code: '<div aria-label={loading ? "Loading" : undefined} />',
      errors: [{ messageId: "prohibitedAriaLabel", data: { attribute: "aria-label", tag: "div" } }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-prohibited-aria-label"])).resolves.toBeGreaterThan(0);
});
