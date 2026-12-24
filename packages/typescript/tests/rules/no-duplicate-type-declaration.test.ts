// vitest: shared-module-graph
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { parseSync } from "oxc-parser";
import { expect, it } from "vitest";

import rule from "../../src/rules/no-duplicate-type-declaration.js";
import type { Context, ESTree } from "../../src/types.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "no-duplicate-type-declaration-"));
const files: Record<string, string> = {
  "src/models/slots.ts": "export type SlotKind = 'text' | 'number';\nexport interface Slot {\n  id: string;\n  kind: SlotKind;\n}\n",
  "src/audio/worklet.ts": "import { z } from 'zod';\nconst TapMessageSchema = z.discriminatedUnion('type', [\n  z.object({ type: z.literal('frames'), frames: z.instanceof(Float32Array) }),\n  z.object({ type: z.literal('done') }),\n]);\n",
  "src/runs/history.tsx": "export interface RunsPage {\n  nextCursor: null | string;\n  runs: readonly string[];\n}\n",
  "src/editor/toolbar.tsx": "type Direction = \"ltr\" | \"rtl\";\n",
  "src/calls/bubble.tsx": "interface BubbleStyle {\n  label: string;\n  side: 'left' | 'right';\n}\n",
  "src/pages/list.tsx": "import { z } from 'zod';\nconst SearchParamsSchema = z.object({ cursor: z.string().optional(), limit: z.coerce.number() });\n",
  "src/errors/detail.ts": "import { z } from 'zod';\nconst DetailSchema = z.object({ detail: z.string() });\n",
  "src/models/slots.test.ts": "interface Probe {\n  id: string;\n  kind: string;\n}\n",
};
const schema = (body: string): string => `import { z } from 'zod';\n${body}\n`;
const nearMisses = [
  ["space", "export type Label = 'a b' | 'end';", "type Label = 'ab' | 'end';"],
  ["url", "export type Link = 'https://one.invalid' | 'end';", "type Link = 'https://two.invalid' | 'end';"],
  ["comment", "export type Marker = '/*one*/' | 'end';", "type Marker = '/*two*/' | 'end';"],
  ["separator", "export type SymbolKind = 'a;b' | 'end';", "type SymbolKind = 'a,b' | 'end';"],
  ["key", "export type Keyed = { 'é a': string; count: number };", "type Keyed = { 'éa': string; count: number };"],
  ["regexp", schema("export const Pattern = z.object({ id: z.string().regex(/a b/), count: z.number() });"),
    schema("const Pattern = z.object({ id: z.string().regex(/ab/), count: z.number() });")],
  ["template", schema("export const Template = z.object({ id: z.literal(`a b`), count: z.number() });"),
    schema("const Template = z.object({ id: z.literal(`ab`), count: z.number() });")],
] as const;
for (const [caseName, owner] of nearMisses) files[`src/${caseName}-owner.ts`] = owner;

const listedOwner = "type Listed = { id: string; count: number };\nexport type { Listed as PublicListed };";
files["src/listed-owner.ts"] = listedOwner;
files["src/semicolon-owner.ts"] = "export type Terminated = 'a' | 'b';";
files["src/lowercase-owner.ts"] = schema("export const lowercase = z.object({ id: z.string(), count: z.number() });");
files["src/branded-owner.ts"] = schema("export const InviteIdSchema = z.uuid().brand<'InviteId'>();\nexport const PlainIdSchema = z.uuid();\nexport const OpenIdSchema = z.uuid().brand();");
files["src/deep-owner.ts"] = schema("export const DeepSchema = z.object({ id: z.string(), state: z.literal('open') });");
files["src/decoded-owner.ts"] = "export type Decoded = '\\u00e9' | 'end';";
files["src/alias-owner.ts"] = "type Alias = 'a' | 'b'; type Other = number; export type { Other as Alias };";
files["src/commented-owner.ts"] = "export interface /* name */ Commented { id: string; count: number; }";
files["src/literal-owner.ts"] = "export type CopiedLiteral = 'é /*data*/ x' | 'end';";
files["src/reexport-owner.ts"] = "type Reexported = 'a' | 'b';\nexport type { Reexported } from './external';";
const manyComments = "/** note */\n".repeat(200);
files["src/comment-runs.ts"] = `const z = 1;\nexport const lowercaseCount = z ${manyComments}+ 1;\nexport const type = z;\nexport { type ${manyComments}};\n`;
files["src/external.ts"] = "export type Reexported = number;";

for (const [path, source] of Object.entries(files)) {
  mkdirSync(join(root, path, ".."), { recursive: true });
  writeFileSync(join(root, path), source);
}
const at = (path: string): string => join(root, path);

it("compares a deeply chained schema with its same-name peer", () => {
  const filename = at("src/deep-copy.ts");
  const text = schema(`const DeepSchema = z.object({ id: z.string()${".optional()".repeat(2100)}, state: z.literal('open') });`);
  const { program, errors } = parseSync(filename, text, { lang: "ts", sourceType: "module" });
  expect(errors).toEqual([]);

  const diagnostics: Parameters<Context["report"]>[0][] = [];
  const { Program } = rule.createOnce({
    cwd: root,
    filename,
    sourceCode: { text },
    report: (diagnostic) => { diagnostics.push(diagnostic); },
  } as Context);
  expect(Program).toBeTypeOf("function");
  Program?.(program as unknown as ESTree.Program);
  expect(diagnostics).toEqual([]);
});

ruleTester({ cwd: root }).run("no-duplicate-type-declaration", rule, {
  valid: [
    { filename: at("src/brand-other-copy.ts"), code: schema("const InviteIdSchema = z.uuid().brand<'TeamInviteId'>();") },
    { filename: at("src/brand-base-copy.ts"), code: schema("const InviteIdSchema = z.string().brand<'InviteId'>();") },
    { filename: at("src/unbranded-copy.ts"), code: schema("const PlainIdSchema = z.uuid();\nconst OpenIdSchema = z.uuid().brand();") },
    { filename: at("src/alias-copy.ts"), code: "export type Alias = 'a' | 'b';" },
    { filename: at("src/reexport-copy.ts"), code: "export type Reexported = 'a' | 'b';" },
    ...nearMisses.map(([caseName, , code]) => ({ filename: at(`src/${caseName}-copy.ts`), code })),
    { filename: at("src/listed-owner.ts"), code: listedOwner },
    { filename: at("src/models/slots.ts"), code: files["src/models/slots.ts"] ?? "" },
    { filename: at("src/editor/slot-config.tsx"), code: "import type { Slot } from '../models/slots';\nexport const first = (slots: readonly Slot[]) => slots[0];\n" },
    { filename: at("src/calls/transcript.tsx"), code: "interface RoleStyle {\n  label: string;\n  side: 'left' | 'right';\n}\n" },
    { filename: at("src/pages/approvals.tsx"), code: "import { z } from 'zod';\nconst SearchParamsSchema = z.object({ cursor: z.string().optional(), name: z.string() });\n" },
    { filename: at("src/connectors/actions.ts"), code: "import { z } from 'zod';\nconst DetailSchema = z.object({ detail: z.string() });\n" },
    { filename: at("src/models/slots-copy.test.ts"), code: "interface Slot {\n  id: string;\n  kind: SlotKind;\n}\n" },
    { filename: at("src/probe.ts"), code: "export function probe() {\n  interface Slot {\n    id: string;\n    kind: string;\n  }\n  return {} as Slot;\n}\n" },
    { filename: at("src/runs/card.tsx"), code: "export interface RunsPage {\n  nextCursor: null | string;\n  runs: readonly number[];\n}\n" },
    { filename: at("src/editor/direction.ts"), code: "export type Direction = 'ltr' | 'rtl';\n" },
  ],
  invalid: [
    { filename: at("src/branded-copy.ts"), code: schema('const InviteIdSchema = z\n  .uuid()\n  .brand<"InviteId">();'), errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/listed-copy.ts"), code: "type Listed = { id: string; count: number };", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/semicolon-copy.ts"), code: "type Terminated = 'a' | 'b'", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/lowercase-copy.ts"), code: schema("const lowercase = z.object({ id: z.string(), count: z.number() });"), errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/commented-copy.ts"), code: "interface Commented { id: string; count: number; }", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/decoded-copy.ts"), code: 'type Decoded = "é" | "end";', errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/literal-copy.ts"), code: 'type CopiedLiteral = "é /*data*/ x" | "end";', output: null, errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/editor/slot-config.tsx"), code: "import type { SlotKind } from '../models/slots';\ninterface Slot {\n  id: string; kind: SlotKind\n}\n", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/record/recorder.tsx"), code: "import { z } from 'zod';\nconst TapMessageSchema = z.discriminatedUnion(\"type\", [\n  z.object({ type: z.literal(\"frames\"), frames: z.instanceof(Float32Array) }),\n  z.object({ type: z.literal(\"done\") })\n]);\n", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/runs/card.tsx"), code: "export interface RunsPage {\n  // the next page\n  nextCursor: null | string;\n  runs: readonly string[];\n}\n", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/editor/rich-text.tsx"), code: "type Direction = 'ltr' | 'rtl';\n", errors: [{ messageId: "duplicateType" }] },
  ],
});
