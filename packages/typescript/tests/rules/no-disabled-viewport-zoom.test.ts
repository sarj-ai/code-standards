import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-disabled-viewport-zoom.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("no-disabled-viewport-zoom", rule, {
  valid: [
    {
      name: "accepts Next.js viewport export without zoom restrictions",
      code: `export const viewport = { width: "device-width", initialScale: 1, viewportFit: "cover" };`,
    },
    {
      name: "accepts Next.js viewport export with userScalable: true and maximumScale >= 2",
      code: `export const viewport = { width: "device-width", initialScale: 1, maximumScale: 5, userScalable: true };`,
    },
    {
      name: "accepts maximumScale equal to 2",
      code: `export const viewport = { width: "device-width", maximumScale: 2 };`,
    },
    {
      name: "accepts accessible JSX <meta name='viewport'>",
      code: `export const Head = () => <meta name="viewport" content="width=device-width, initial-scale=1" />;`,
    },
    {
      name: "accepts JSX <meta name='viewport'> with user-scalable=yes and maximum-scale=5",
      code: `export const Head = () => <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=5, user-scalable=yes" />;`,
    },
    {
      name: "ignores non-viewport <meta> elements",
      code: `export const Head = () => <meta name="description" content="user-scalable=no, maximum-scale=1" />;`,
    },
    {
      name: "ignores non-viewport domain objects with maximumScale alone",
      code: `const chartConfig = { maximumScale: 1, axis: "y" };`,
    },
    {
      name: "ignores dynamic maximumScale expressions",
      code: `export const viewport = { width: "device-width", maximumScale: maxZoom };`,
    },
  ],
  invalid: [
    {
      name: "reports Next.js viewport export with maximumScale: 1 and userScalable: false",
      code: `export const viewport = { width: "device-width", initialScale: 1, maximumScale: 1, userScalable: false };`,
      errors: [
        { messageId: "maximumScaleTooLow", data: { value: "1" } },
        { messageId: "userScalableDisabled" },
      ],
    },
    {
      name: "reports typed Viewport export with only maximumScale < 2",
      code: `export const viewport: Viewport = { maximumScale: 1.5 };`,
      errors: [{ messageId: "maximumScaleTooLow", data: { value: "1.5" } }],
    },
    {
      name: "reports generateViewport returning userScalable: false",
      code: `export function generateViewport() { return { userScalable: false }; }`,
      errors: [{ messageId: "userScalableDisabled" }],
    },
    {
      name: "reports arrow generateViewport returning maximumScale: 1",
      code: `export const generateViewport = () => ({ maximumScale: 1 });`,
      errors: [{ messageId: "maximumScaleTooLow", data: { value: "1" } }],
    },
    {
      name: "reports satisfies Viewport with userScalable: false",
      code: `const cfg = { userScalable: false } satisfies Viewport;`,
      errors: [{ messageId: "userScalableDisabled" }],
    },
    {
      name: "reports JSX <meta name='viewport'> with user-scalable=no and maximum-scale=1",
      code: `export const Head = () => <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no" />;`,
      errors: [
        { messageId: "metaMaximumScaleTooLow", data: { value: "1" } },
        { messageId: "metaUserScalableDisabled", data: { value: "no" } },
      ],
    },
    {
      name: "reports JSX <meta name='viewport'> with user-scalable=0 and semicolon delimiter",
      code: `export const Head = () => <meta name="viewport" content="width=device-width; user-scalable=0" />;`,
      errors: [{ messageId: "metaUserScalableDisabled", data: { value: "0" } }],
    },
    {
      name: "reports legacy metadata.viewport string disabling zoom",
      code: `export const metadata = { title: "App", viewport: "width=device-width, initial-scale=1, maximum-scale=1.0" };`,
      errors: [{ messageId: "metaMaximumScaleTooLow", data: { value: "1.0" } }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-disabled-viewport-zoom"])).resolves.toBeGreaterThan(0);
});
