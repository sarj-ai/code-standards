// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-legacy-viewport-height-class.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("no-legacy-viewport-height-class", rule, {
  valid: [
    '<main className="h-dvh min-h-dvh max-h-svh" />',
    '<main className="h-[calc(100dvh-4rem)] w-screen" />',
    '<div title="h-screen" />',
    'const shell = cn("min-h-dvh flex");',
    { code: '<main className="h-screen" />', filename: "/repo/src/shell.test.tsx" },
    { code: '<main className="h-screen" />', filename: "/repo/src/generated/shell.tsx" },
  ],
  invalid: [
    {
      code: '<main className="h-screen flex" />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "h-screen", replacement: "h-dvh" },
          suggestions: [
            { messageId: "replaceWithDvh", output: '<main className="h-dvh flex" />' },
          ],
        },
      ],
    },
    {
      code: '<main className="md:min-h-screen max-h-[100vh]" />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: {
            utility: "md:min-h-screen max-h-[100vh]",
            replacement: "md:min-h-dvh max-h-dvh",
          },
          suggestions: [
            {
              messageId: "replaceWithDvh",
              output: '<main className="md:min-h-dvh max-h-dvh" />',
            },
          ],
        },
      ],
    },
    {
      code: '<div className={cn("h-[calc(100vh-4rem)]", open && "min-h-[100vh]")} />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: {
            utility: "h-[calc(100vh-4rem)]",
            replacement: "h-[calc(100dvh-4rem)]",
          },
          suggestions: [
            {
              messageId: "replaceWithDvh",
              output: '<div className={cn("h-[calc(100dvh-4rem)]", open && "min-h-[100vh]")} />',
            },
          ],
        },
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "min-h-[100vh]", replacement: "min-h-dvh" },
          suggestions: [
            {
              messageId: "replaceWithDvh",
              output: '<div className={cn("h-[calc(100vh-4rem)]", open && "min-h-dvh")} />',
            },
          ],
        },
      ],
    },
    {
      code: 'const modal = cva("max-h-[calc(100vh-2rem)]");',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: {
            utility: "max-h-[calc(100vh-2rem)]",
            replacement: "max-h-[calc(100dvh-2rem)]",
          },
          suggestions: [
            {
              messageId: "replaceWithDvh",
              output: 'const modal = cva("max-h-[calc(100dvh-2rem)]");',
            },
          ],
        },
      ],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-legacy-viewport-height-class"])).resolves.toBeGreaterThan(0);
});
