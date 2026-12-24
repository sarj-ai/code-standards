// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-legacy-viewport-height-class.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

function legacyHeight(utility: string, replacement: string, output: { dvh: string; svh: string }) {
  return {
    messageId: "noLegacyViewportHeightClass",
    data: { utility, replacement },
    suggestions: [
      { messageId: "replaceWithDvh", output: output.dvh },
      { messageId: "replaceWithSvh", output: output.svh },
    ],
  };
}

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
      errors: [legacyHeight("minHeight: calc(100vh - 4rem)", "minHeight: calc(100dvh - 4rem)", {
        dvh: '<main style={{ width: w, minHeight: "calc(100dvh - 4rem)" }} />',
        svh: '<main style={{ width: w, minHeight: "calc(100svh - 4rem)" }} />',
      })],
    },
    {
      code: '<main className="h-screen flex" />',
      errors: [legacyHeight("h-screen", "h-dvh", {
        dvh: '<main className="h-dvh flex" />',
        svh: '<main className="h-svh flex" />',
      })],
    },
    {
      code: '<main className="md:min-h-screen max-h-[100vh]" />',
      errors: [legacyHeight("md:min-h-screen max-h-[100vh]", "md:min-h-dvh max-h-dvh", {
        dvh: '<main className="md:min-h-dvh max-h-dvh" />',
        svh: '<main className="md:min-h-svh max-h-svh" />',
      })],
    },
    {
      code: '<div className={cn("h-[calc(100vh-4rem)]", open && "min-h-[100vh]")} />',
      errors: [
        legacyHeight("h-[calc(100vh-4rem)]", "h-[calc(100dvh-4rem)]", {
          dvh: '<div className={cn("h-[calc(100dvh-4rem)]", open && "min-h-[100vh]")} />',
          svh: '<div className={cn("h-[calc(100svh-4rem)]", open && "min-h-[100vh]")} />',
        }),
        legacyHeight("min-h-[100vh]", "min-h-dvh", {
          dvh: '<div className={cn("h-[calc(100vh-4rem)]", open && "min-h-dvh")} />',
          svh: '<div className={cn("h-[calc(100vh-4rem)]", open && "min-h-svh")} />',
        }),
      ],
    },
    {
      code: 'const modal = cva("max-h-[calc(100vh-2rem)]");',
      errors: [legacyHeight("max-h-[calc(100vh-2rem)]", "max-h-[calc(100dvh-2rem)]", {
        dvh: 'const modal = cva("max-h-[calc(100dvh-2rem)]");',
        svh: 'const modal = cva("max-h-[calc(100svh-2rem)]");',
      })],
    },
    {
      code: '<main className="min-h-screen flex" {...props} />',
      errors: [legacyHeight("min-h-screen", "min-h-dvh", {
        dvh: '<main className="min-h-dvh flex" {...props} />',
        svh: '<main className="min-h-svh flex" {...props} />',
      })],
    },
    {
      code: '<div className={cn("h-screen", className)} {...props} />',
      errors: [legacyHeight("h-screen", "h-dvh", {
        dvh: '<div className={cn("h-dvh", className)} {...props} />',
        svh: '<div className={cn("h-svh", className)} {...props} />',
      })],
    },
    {
      code: '<div className="h-[calc(100vh_-_4rem)] max-h-[min(40rem,_100vh)]" />',
      errors: [legacyHeight("h-[calc(100vh_-_4rem)] max-h-[min(40rem,_100vh)]", "h-[calc(100dvh_-_4rem)] max-h-[min(40rem,_100dvh)]", {
        dvh: '<div className="h-[calc(100dvh_-_4rem)] max-h-[min(40rem,_100dvh)]" />',
        svh: '<div className="h-[calc(100svh_-_4rem)] max-h-[min(40rem,_100svh)]" />',
      })],
    },
    {
      code: '<div className="[height:100vh] md:[min-height:calc(100vh-4rem)] [block-size:100vh]" />',
      errors: [legacyHeight("[height:100vh] md:[min-height:calc(100vh-4rem)] [block-size:100vh]", "h-dvh md:[min-height:calc(100dvh-4rem)] [block-size:100dvh]", {
        dvh: '<div className="h-dvh md:[min-height:calc(100dvh-4rem)] [block-size:100dvh]" />',
        svh: '<div className="h-svh md:[min-height:calc(100svh-4rem)] [block-size:100svh]" />',
      })],
    },
    {
      code: '<div className="h-[100VH]" />',
      errors: [legacyHeight("h-[100VH]", "h-dvh", {
        dvh: '<div className="h-dvh" />',
        svh: '<div className="h-svh" />',
      })],
    },
    {
      code: '<div className="!h-screen md:min-h-screen!" />',
      errors: [legacyHeight("!h-screen md:min-h-screen!", "!h-dvh md:min-h-dvh!", {
        dvh: '<div className="!h-dvh md:min-h-dvh!" />',
        svh: '<div className="!h-svh md:min-h-svh!" />',
      })],
    },
    {
      code: '<div className="h-[var(--app-height,100vh)]" />',
      errors: [legacyHeight("h-[var(--app-height,100vh)]", "h-[var(--app-height,100dvh)]", {
        dvh: '<div className="h-[var(--app-height,100dvh)]" />',
        svh: '<div className="h-[var(--app-height,100svh)]" />',
      })],
    },
    {
      code: '<div className="h-screen h-dvh flex" />',
      errors: [legacyHeight("h-screen", "h-dvh", {
        dvh: '<div className="h-dvh flex" />',
        svh: '<div className="h-svh h-dvh flex" />',
      })],
    },
    {
      name: "suggested fix keeps the last equivalent utility and preserves class spacing",
      code: 'const shell = cn("flex  h-screen  h-40  h-dvh  w-full");',
      errors: [legacyHeight("h-screen", "h-dvh", {
        dvh: 'const shell = cn("flex  h-40  h-dvh  w-full");',
        svh: 'const shell = cn("flex  h-svh  h-40  h-dvh  w-full");',
      })],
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
      errors: [legacyHeight("min-h-screen", "min-h-dvh", {
        dvh: 'const shell = clsx({ "min-h-dvh": full });',
        svh: 'const shell = clsx({ "min-h-svh": full });',
      })],
    },
    {
      code: 'const modal = tv({ base: "max-h-[100vh]" });',
      errors: [legacyHeight("max-h-[100vh]", "max-h-dvh", {
        dvh: 'const modal = tv({ base: "max-h-dvh" });',
        svh: 'const modal = tv({ base: "max-h-svh" });',
      })],
    },
    {
      code: '<div style={{ minHeight: full ? "100vh" : "auto" }} />',
      errors: [legacyHeight("minHeight: 100vh", "minHeight: 100dvh", {
        dvh: '<div style={{ minHeight: full ? "100dvh" : "auto" }} />',
        svh: '<div style={{ minHeight: full ? "100svh" : "auto" }} />',
      })],
    },
    {
      code: '<div style={{ height: pinned && ("calc(100vh - 4rem)" as string) }} />',
      errors: [legacyHeight("height: calc(100vh - 4rem)", "height: calc(100dvh - 4rem)", {
        dvh: '<div style={{ height: pinned && ("calc(100dvh - 4rem)" as string) }} />',
        svh: '<div style={{ height: pinned && ("calc(100svh - 4rem)" as string) }} />',
      })],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(
    verifyRuleExamples(RULES["no-legacy-viewport-height-class"]),
  ).resolves.toBeGreaterThan(0);
});
