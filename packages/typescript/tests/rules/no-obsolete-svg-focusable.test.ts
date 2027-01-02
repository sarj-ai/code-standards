import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-obsolete-svg-focusable.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("no-obsolete-svg-focusable", rule, {
  valid: [
    {
      name: "accepts decorative SVG without focusable",
      code: '<svg aria-hidden="true" viewBox="0 0 24 24" />',
    },
    {
      name: "accepts SVG using standard tabIndex",
      code: '<svg role="img" aria-label="Chart" tabIndex={0} viewBox="0 0 24 24" />',
    },
    {
      name: "ignores custom React component with focusable prop",
      code: '<CustomIcon focusable="false" />',
    },
    {
      name: "ignores non-svg HTML elements",
      code: '<div focusable="false" />',
    },
  ],
  invalid: [
    {
      name: "removes focusable=\"false\" on single-line SVG",
      code: '<svg aria-hidden="true" focusable="false" viewBox="0 0 24 24" />',
      output: '<svg aria-hidden="true" viewBox="0 0 24 24" />',
      errors: [{ messageId: "obsoleteFocusable" }],
    },
    {
      name: "removes focusable=\"false\" at end of attribute list",
      code: '<svg viewBox="0 0 8 10" width="8" height="10" focusable="false" />',
      output: '<svg viewBox="0 0 8 10" width="8" height="10" />',
      errors: [{ messageId: "obsoleteFocusable" }],
    },
    {
      name: "removes focusable={false} and focusable=\"auto\" on multiline and motion.svg",
      code: '<motion.svg\n  aria-hidden="true"\n  focusable={false}\n  viewBox="0 0 24 24"\n/>',
      output: '<motion.svg\n  aria-hidden="true"\n  viewBox="0 0 24 24"\n/>',
      errors: [{ messageId: "obsoleteFocusable" }],
    },
    {
      name: "removes focusable=\"auto\" on m.svg",
      code: '<m.svg focusable="auto" viewBox="0 0 24 24" />',
      output: '<m.svg viewBox="0 0 24 24" />',
      errors: [{ messageId: "obsoleteFocusable" }],
    },
    {
      name: "reports focusable=\"true\" without autofix",
      code: '<svg focusable="true" viewBox="0 0 24 24" />',
      errors: [{ messageId: "replaceFocusableTrue" }],
    },
    {
      name: "reports dynamic focusable expression without autofix",
      code: '<svg focusable={isFocusable} viewBox="0 0 24 24" />',
      errors: [{ messageId: "replaceFocusableTrue" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-obsolete-svg-focusable"])).resolves.toBeGreaterThan(0);
});
