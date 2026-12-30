// vitest: shared-module-graph
import { spawnSync } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { expect, it } from "vitest";

import { NO_UNNECESSARY_DIV_WRAPPER_DOCUMENTATION as DOCS } from "../../src/docs/no-unnecessary-div-wrapper.js";
import rule from "../../src/rules/no-unnecessary-div-wrapper.js";
import { ruleTester } from "./_tester.js";

const [styledOrDirect, bareDivWrapper] = DOCS.examples;
const unwrappedCard = "const el = (\n  <main>\n    <Card title='Overview' />\n  </main>\n);";
const unwrappedSiblings = "const el = <main><section /><footer /></main>;";

ruleTester().run("no-unnecessary-div-wrapper", rule, {
  valid: [
    { filename: "src/panel.tsx", code: styledOrDirect.files[0].source },
    { filename: "src/panel.tsx", code: "const el = <div className='p-4'><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div style={{ '--gap': '8px' }}><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div className={cls}><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div {...props}><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div key={id}><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div ref={boxRef}><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div role='region'><Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div><Header /><Body /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div>Hello</div>;" },
    { filename: "src/panel.tsx", code: "const el = <div> <Card /></div>;" },
    { filename: "src/panel.tsx", code: "const el = <div><Card />&nbsp;</div>;" },
    { filename: "src/panel.tsx", code: "const el = <div><Card />&#10;</div>;" },
    { filename: "src/panel.tsx", code: "const el = <div>{content}</div>;" },
    { filename: "src/panel.tsx", code: "const el = <div />;" },
    { filename: "src/panel.tsx", code: unwrappedCard },
    { filename: "src/panel.tsx", code: unwrappedSiblings },
    ...[
      "<div className='flex flex-col gap-3'><Input /><div><Button /></div></div>",
      "<div className='grid gap-3'>{open ? <Form /> : <div><Button /></div>}</div>",
      "<div className={cn('flex flex-col', tone)}>{open && <><div><Button /></div></>}</div>",
      "<div className='flex gap-4 items-stretch'><div><img src={src} /></div><Json /></div>",
      "<Page><Header /><div><Button>Open</Button></div></Page>",
      "<main><List />{viewer ? <div><Button>Open</Button></div> : <Actions />}</main>",
      "<li><div><a href={url}>Ticket</a></div>{picker(ticket)}</li>",
      "<><Header /><div><Button>Open</Button></div></>",
      "<main><p>Intro</p><div><p className='inline-block'>Note</p></div></main>",
    ].map((element) => ({ filename: "src/panel.tsx", code: `const el = ${element};` })),
    { filename: "src/panel.test.tsx", code: bareDivWrapper.files[0].source },
  ],
  invalid: [
    ...[
      "<div className='flex items-center'><div><h3>Title</h3></div><Switch /></div>",
      "<div className='grid place-items-center'><div><Card /></div></div>",
      "<div className='md:flex'><div><Card /></div></div>",
      "<div className='flex flex-col' {...props}><div><Card /></div></div>",
      "<div className='flex flex-col'><Panel action={<div><Button /></div>} /></div>",
      "<main><Header /><div><p className='text-sm'>Note</p></div></main>",
      "<main><Header /><div><table /></div></main>",
      "<div className='flex flex-col'><div><div><Button /></div></div><Footer /></div>",
      "<main>{/* Only child */}<div><Button /></div></main>",
    ].map((element) => ({
      filename: "src/panel.tsx",
      code: `const el = ${element};`,
      errors: [{ messageId: "unnecessaryDiv" as const }],
    })),
    {
      filename: "src/panel.tsx",
      code: bareDivWrapper.files[0].source,
      errors: [{ messageId: "unnecessaryDiv", suggestions: [] }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = (\n  <main>\n    <div>\n      <Card title='Overview' />\n    </div>\n  </main>\n);",
      errors: [
        {
          messageId: "unnecessaryDiv",
          suggestions: [{ messageId: "unwrapDiv", output: unwrappedCard }],
        },
      ],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <section><div><form onSubmit={send}>Send</form></div><Footer /></section>;",
      errors: [
        {
          messageId: "unnecessaryDiv",
          suggestions: [
            {
              messageId: "unwrapDiv",
              output: "const el = <section><form onSubmit={send}>Send</form><Footer /></section>;",
            },
          ],
        },
      ],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <section><div><main><div><div><Card /></div></div></main></div></section>;",
      errors: [
        {
          messageId: "unnecessaryDiv",
          suggestions: [{ messageId: "unwrapDiv", output: "const el = <section><main><Card /></main></section>;" }],
        },
        { messageId: "unnecessaryDiv", suggestions: [] },
        { messageId: "unnecessaryDiv", suggestions: [] },
      ],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <main><div><section /></div><div><footer /></div></main>;",
      errors: [
        {
          messageId: "unnecessaryDiv",
          suggestions: [{ messageId: "unwrapDiv", output: unwrappedSiblings }],
        },
        { messageId: "unnecessaryDiv", suggestions: [] },
      ],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <main><Header /><div><div><Button /></div></div></main>;",
      errors: [
        {
          messageId: "unnecessaryDiv",
          suggestions: [
            { messageId: "unwrapDiv", output: "const el = <main><Header /><div><Button /></div></main>;" },
          ],
        },
      ],
    },
    {
      filename: "src/panel.tsx",
      code: `const el = ${"<div>".repeat(60)}<Button />${"</div>".repeat(60)};`,
      errors: 60,
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <div><Widget extends Base /></div>;",
      errors: [{ messageId: "unnecessaryDiv", suggestions: [] }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <><div><Widget extends Base /></div></>;",
      errors: [
        {
          messageId: "unnecessaryDiv",
          suggestions: [{ messageId: "unwrapDiv", output: "const el = <><Widget extends Base /></>;" }],
        },
      ],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <main><div>{/* Preserve this comment */}<Card /></div></main>;",
      errors: [{ messageId: "unnecessaryDiv", suggestions: [] }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <main><div /* Preserve this comment */><Card /></div></main>;",
      errors: [{ messageId: "unnecessaryDiv", suggestions: [] }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <main><div><Card /></div /* Preserve this comment */></main>;",
      errors: [{ messageId: "unnecessaryDiv", suggestions: [] }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <main><div><Card /* Preserve this comment */ /></div></main>;",
      errors: [
        {
          messageId: "unnecessaryDiv",
          suggestions: [
            { messageId: "unwrapDiv", output: "const el = <main><Card /* Preserve this comment */ /></main>;" },
          ],
        },
      ],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <main><div className=''><Card /></div></main>;",
      errors: [{ messageId: "unnecessaryDiv", suggestions: [] }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <div className='   '><Card /></div>;",
      errors: [{ messageId: "unnecessaryDiv" }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <div className={``} style={{}}><Card /></div>;",
      errors: [{ messageId: "unnecessaryDiv" }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <div className={undefined}><Card /></div>;",
      errors: [{ messageId: "unnecessaryDiv" }],
    },
    {
      filename: "src/panel.tsx",
      code: "const el = <main><div className={cn('', undefined, false)} style={null}><Card /></div></main>;",
      errors: [{ messageId: "unnecessaryDiv", suggestions: [] }],
    },
  ],
});

it("applies native suggestions in one pass and preserves inline suppressions", async () => {
  const root = await mkdtemp(join(tmpdir(), "sarj-div-wrappers-"));
  const config = join(root, "oxlint.json");
  const fixture = join(root, "wrappers.tsx");
  const input = [
    "export const nested = <section><div><main><div><Card /></div></main></div></section>;",
    "export const touching = <main><div><section /></div><div><footer /></div></main>;",
    "export const separate = <main><div><section /></div>\n  <div><footer /></div></main>;",
    "export const attribute = <main><div><Widget extends Base /></div></main>;",
    "",
  ].join("\n");
  const output = [
    "export const nested = <section><main><Card /></main></section>;",
    "export const touching = <main><section /><footer /></main>;",
    "export const separate = <main><section />\n  <footer /></main>;",
    "export const attribute = <main><Widget extends Base /></main>;",
    "",
  ].join("\n");
  const directiveSource = [
    "export const view = <main><div><section>{/* oxlint-disable-next-line */}</section>\n</div> <div><footer /></div></main>;",
    "export const nested = <main><div><section>\n  {/* oxlint-disable-next-line */}\n  <div><Card /></div>\n</section></div></main>;",
    "",
  ].join("\n");

  try {
    await Promise.all([
      writeFile(config, JSON.stringify({
        plugins: [],
        categories: { correctness: "off" },
        jsPlugins: [{ name: "@sarj", specifier: join(import.meta.dirname, "../../dist/index.js") }],
        rules: { "@sarj/no-unnecessary-div-wrapper": "error" },
      })),
      writeFile(fixture, input),
    ]);
    const executable = join(import.meta.dirname, "../../node_modules/.bin/oxlint");
    const args = ["--config", config, "--threads", "1", "--fix-suggestions", fixture];
    const expectedExitStatuses = [[0, 1], [0]];
    for (const [index, statuses] of expectedExitStatuses.entries()) {
      const result = spawnSync(executable, args, { cwd: root, encoding: "utf8", timeout: 15_000 });
      expect(statuses, `${result.stdout}\n${result.stderr}`).toContain(result.status);
      expect(await readFile(fixture, "utf8"), `pass ${index + 1}`).toBe(output);
    }

    await writeFile(fixture, directiveSource);
    const directiveRun = spawnSync(executable, args, { cwd: root, encoding: "utf8", timeout: 15_000 });
    expect(directiveRun.status, `${directiveRun.stdout}\n${directiveRun.stderr}`).toBe(1);
    expect(await readFile(fixture, "utf8")).toBe(directiveSource);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
