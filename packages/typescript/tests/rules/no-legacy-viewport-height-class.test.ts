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
    'const shell = cn("flex  h-40  h-dvh  w-full");',
    { code: '<main className="h-screen" />', filename: "/repo/src/shell.test.tsx" },
    { code: '<main className="h-screen" />', filename: "/repo/src/shell.stories.tsx" },
    { code: '<main className="h-screen" />', filename: "/repo/src/generated/shell.tsx" },
    '// @generated\nexport const x = <main className="h-screen" />;',
    '<main className="h-screen" className="h-dvh" />',
    '<main className="print:h-screen md:print:min-h-screen" />',
    '<div className="h-[var(--app-100vh)]" />',
    '<div className="h-[calc(0.100vh+1rem)]" />',
    '<div className="max-h-[85vh] min-h-[60vh]" />',
    'const shell = clsx({ "h-screen": false });',
    '<main style={{ width: w, height: "100dvh", minHeight: "calc(100svh - 4rem)" }} />',
    '<main style={{ height: "var(--app-100vh)", maxHeight: "85vh" }} />',
  ],
  invalid: [
    {
      code: '<main style={{ width: w, minHeight: "calc(100vh - 4rem)" }} />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: {
            utility: "minHeight: calc(100vh - 4rem)",
            replacement: "minHeight: calc(100dvh - 4rem)",
          },
          suggestions: [
            {
              messageId: "replaceWithDvh",
              output: '<main style={{ width: w, minHeight: "calc(100dvh - 4rem)" }} />',
            },
            {
              messageId: "replaceWithSvh",
              output: '<main style={{ width: w, minHeight: "calc(100svh - 4rem)" }} />',
            },
          ],
        },
      ],
    },
    {
      code: '<main className="h-screen flex" />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "h-screen", replacement: "h-dvh" },
          suggestions: [
            { messageId: "replaceWithDvh", output: '<main className="h-dvh flex" />' },
            { messageId: "replaceWithSvh", output: '<main className="h-svh flex" />' },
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
            {
              messageId: "replaceWithSvh",
              output: '<main className="md:min-h-svh max-h-svh" />',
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
            {
              messageId: "replaceWithSvh",
              output: '<div className={cn("h-[calc(100svh-4rem)]", open && "min-h-[100vh]")} />',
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
            {
              messageId: "replaceWithSvh",
              output: '<div className={cn("h-[calc(100vh-4rem)]", open && "min-h-svh")} />',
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
            {
              messageId: "replaceWithSvh",
              output: 'const modal = cva("max-h-[calc(100svh-2rem)]");',
            },
          ],
        },
      ],
    },
    {
      code: '<main className="min-h-screen flex" {...props} />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "min-h-screen", replacement: "min-h-dvh" },
          suggestions: [
            {
              messageId: "replaceWithDvh",
              output: '<main className="min-h-dvh flex" {...props} />',
            },
            {
              messageId: "replaceWithSvh",
              output: '<main className="min-h-svh flex" {...props} />',
            },
          ],
        },
      ],
    },
    {
      code: '<div className={cn("h-screen", className)} {...props} />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "h-screen", replacement: "h-dvh" },
          suggestions: [
            {
              messageId: "replaceWithDvh",
              output: '<div className={cn("h-dvh", className)} {...props} />',
            },
            {
              messageId: "replaceWithSvh",
              output: '<div className={cn("h-svh", className)} {...props} />',
            },
          ],
        },
      ],
    },
    {
      code: '<div className="h-[calc(100vh_-_4rem)] max-h-[min(40rem,_100vh)]" />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: {
            utility: "h-[calc(100vh_-_4rem)] max-h-[min(40rem,_100vh)]",
            replacement: "h-[calc(100dvh_-_4rem)] max-h-[min(40rem,_100dvh)]",
          },
          suggestions: [
            {
              messageId: "replaceWithDvh",
              output: '<div className="h-[calc(100dvh_-_4rem)] max-h-[min(40rem,_100dvh)]" />',
            },
            {
              messageId: "replaceWithSvh",
              output: '<div className="h-[calc(100svh_-_4rem)] max-h-[min(40rem,_100svh)]" />',
            },
          ],
        },
      ],
    },
    {
      code: '<div className="[height:100vh] md:[min-height:calc(100vh-4rem)] [block-size:100vh]" />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: {
            utility: "[height:100vh] md:[min-height:calc(100vh-4rem)] [block-size:100vh]",
            replacement: "h-dvh md:[min-height:calc(100dvh-4rem)] [block-size:100dvh]",
          },
          suggestions: [
            {
              messageId: "replaceWithDvh",
              output:
                '<div className="h-dvh md:[min-height:calc(100dvh-4rem)] [block-size:100dvh]" />',
            },
            {
              messageId: "replaceWithSvh",
              output:
                '<div className="h-svh md:[min-height:calc(100svh-4rem)] [block-size:100svh]" />',
            },
          ],
        },
      ],
    },
    {
      code: '<div className="h-[100VH]" />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "h-[100VH]", replacement: "h-dvh" },
          suggestions: [
            { messageId: "replaceWithDvh", output: '<div className="h-dvh" />' },
            { messageId: "replaceWithSvh", output: '<div className="h-svh" />' },
          ],
        },
      ],
    },
    {
      code: '<div className="!h-screen md:min-h-screen!" />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: {
            utility: "!h-screen md:min-h-screen!",
            replacement: "!h-dvh md:min-h-dvh!",
          },
          suggestions: [
            { messageId: "replaceWithDvh", output: '<div className="!h-dvh md:min-h-dvh!" />' },
            { messageId: "replaceWithSvh", output: '<div className="!h-svh md:min-h-svh!" />' },
          ],
        },
      ],
    },
    {
      code: '<div className="h-[var(--app-height,100vh)]" />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: {
            utility: "h-[var(--app-height,100vh)]",
            replacement: "h-[var(--app-height,100dvh)]",
          },
          suggestions: [
            {
              messageId: "replaceWithDvh",
              output: '<div className="h-[var(--app-height,100dvh)]" />',
            },
            {
              messageId: "replaceWithSvh",
              output: '<div className="h-[var(--app-height,100svh)]" />',
            },
          ],
        },
      ],
    },
    {
      code: '<div className="h-screen h-dvh flex" />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "h-screen", replacement: "h-dvh" },
          suggestions: [
            { messageId: "replaceWithDvh", output: '<div className="h-dvh flex" />' },
            { messageId: "replaceWithSvh", output: '<div className="h-svh h-dvh flex" />' },
          ],
        },
      ],
    },
    {
      name: "suggested fix keeps the last equivalent utility and preserves class spacing",
      code: 'const shell = cn("flex  h-screen  h-40  h-dvh  w-full");',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "h-screen", replacement: "h-dvh" },
          suggestions: [
            {
              messageId: "replaceWithDvh",
              output: 'const shell = cn("flex  h-40  h-dvh  w-full");',
            },
            {
              messageId: "replaceWithSvh",
              output: 'const shell = cn("flex  h-svh  h-40  h-dvh  w-full");',
            },
          ],
        },
      ],
    },
    {
      name: "does not suggest deduplicating classes separated by a non-breaking space",
      code: '<div className="h-screen h-dvh\u00a0other" />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "h-screen", replacement: "h-dvh" },
          suggestions: [],
        },
      ],
    },
    {
      code: "<div className={`h-screen ${extra}`} />",
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "h-screen", replacement: "h-dvh" },
          suggestions: [],
        },
      ],
    },
    {
      code: '<main className={"\\u0068-screen"} />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "h-screen", replacement: "h-dvh" },
          suggestions: [],
        },
      ],
    },
    {
      code: '<main className={"\\x68-screen"} />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "h-screen", replacement: "h-dvh" },
          suggestions: [],
        },
      ],
    },
    {
      code: '<main className="h-screen &#38; flex" />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "h-screen", replacement: "h-dvh" },
          suggestions: [],
        },
      ],
    },
    {
      code: 'const shell = cn("\\u0068-screen");',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "h-screen", replacement: "h-dvh" },
          suggestions: [],
        },
      ],
    },
    {
      code: 'const shell = clsx({ "min-h-screen": full });',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "min-h-screen", replacement: "min-h-dvh" },
          suggestions: [
            { messageId: "replaceWithDvh", output: 'const shell = clsx({ "min-h-dvh": full });' },
            { messageId: "replaceWithSvh", output: 'const shell = clsx({ "min-h-svh": full });' },
          ],
        },
      ],
    },
    {
      code: 'const modal = tv({ base: "max-h-[100vh]" });',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "max-h-[100vh]", replacement: "max-h-dvh" },
          suggestions: [
            { messageId: "replaceWithDvh", output: 'const modal = tv({ base: "max-h-dvh" });' },
            { messageId: "replaceWithSvh", output: 'const modal = tv({ base: "max-h-svh" });' },
          ],
        },
      ],
    },
    {
      code: '<div style={{ minHeight: full ? "100vh" : "auto" }} />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "minHeight: 100vh", replacement: "minHeight: 100dvh" },
          suggestions: [
            { messageId: "replaceWithDvh", output: '<div style={{ minHeight: full ? "100dvh" : "auto" }} />' },
            { messageId: "replaceWithSvh", output: '<div style={{ minHeight: full ? "100svh" : "auto" }} />' },
          ],
        },
      ],
    },
    {
      code: '<div style={{ height: pinned && ("calc(100vh - 4rem)" as string) }} />',
      errors: [
        {
          messageId: "noLegacyViewportHeightClass",
          data: { utility: "height: calc(100vh - 4rem)", replacement: "height: calc(100dvh - 4rem)" },
          suggestions: [
            { messageId: "replaceWithDvh", output: '<div style={{ height: pinned && ("calc(100dvh - 4rem)" as string) }} />' },
            { messageId: "replaceWithSvh", output: '<div style={{ height: pinned && ("calc(100svh - 4rem)" as string) }} />' },
          ],
        },
      ],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(
    verifyRuleExamples(RULES["no-legacy-viewport-height-class"]),
  ).resolves.toBeGreaterThan(0);
});
