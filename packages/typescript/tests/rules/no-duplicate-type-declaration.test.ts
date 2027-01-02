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
files["src/reordered-string-owner.ts"] = 'export type ReorderedString = "a" | "b" | "\\u00e9";';
files["src/dedup-owner.ts"] = 'export type DedupUnion = "a" | "b";';
files["src/numeric-owner.ts"] = "export type NumericUnion = 1 | -1 | 0x10;";
files["src/bool-owner.ts"] = "export type BoolUnion = true | false;";
files["src/bigint-owner.ts"] = "export type BigIntUnion = 1n | -2n;";
files["src/template-union-owner.ts"] = "export type TemplateUnion = `alpha` | `beta`;";
files["src/mixed-literal-owner.ts"] = 'export type MixedLiteral = "1" | 1 | true | 1n;';
files["src/generic-union-owner.ts"] = 'export type GenericUnion<T = "x"> = "a" | "b";';
files["src/ambient-union-owner.ts"] = 'export declare type AmbientUnion = "a" | "b";';
files["src/enum-order-owner.ts"] = schema('export const EnumOrderSchema = z.enum(["a", "b"]);');
files["src/obj-order-owner.ts"] = "export type ObjOrder = { a: string; b: number };";
files["src/iface-order-owner.ts"] = "export interface IfaceOrder { a: string; b: number }";
files["src/nullable-literal-owner.ts"] = 'export type NullableLiteral = "a" | null;';
files["src/primitive-union-owner.ts"] = "export type PrimitiveUnion = string | number;";
files["src/single-member-union-owner.ts"] = "export type SingleMemberUnion = { a: string } | null;";
files["src/discriminated-owner.ts"] = "export type StorageRead = { error: unknown; ok: false } | { ok: true; value: null | string };";
files["src/generic-step-owner.ts"] = "export type Step<T> = Refused | { ok: true; value: T };";
files["src/chat-action-owner.ts"] = 'export type ChatAction =\n  | { type: "a"; id: string }\n  | { type: "b" };';
files["src/reexport-owner.ts"] = "type Reexported = 'a' | 'b';\nexport type { Reexported } from './external';";
const manyComments = "/** note */\n".repeat(200);
files["src/comment-runs.ts"] = `const z = 1;\nexport const lowercaseCount = z ${manyComments}+ 1;\nexport const type = z;\nexport { type ${manyComments}};\n`;
files["src/external.ts"] = "export type Reexported = number;";

const app = (name: string, more: object = {}): string => JSON.stringify({ name, ...more });
const PLAN = "export interface Plan { id: string; price: number }";
Object.assign(files, {
  "apps/one/package.json": app("one"), "apps/one/src/plan.ts": PLAN,
  "apps/two/package.json": app("two"), "apps/two/src/keep.ts": "export const keep = 1;",
  "apps/three/package.json": app("three", { dependencies: { one: "file:../one" } }), "apps/three/src/fee.ts": PLAN.replace("Plan", "Fee"),
  "linked/package.json": app("linked", { workspaces: ["*"] }),
  "linked/one/package.json": app("linked-one"), "linked/one/src/plan.ts": PLAN.replace("Plan", "LinkedPlan"),
  "linked/two/package.json": app("linked-two"), "linked/two/src/keep.ts": "export const keep = 1;",
  "pnpm/pnpm-workspace.yaml": "packages: ['*']",
  "pnpm/one/package.json": app("pnpm-one"), "pnpm/one/src/plan.ts": PLAN.replace("Plan", "PnpmPlan"),
  "pnpm/two/package.json": app("pnpm-two"), "pnpm/two/src/keep.ts": "export const keep = 1;",
  "ws-apps/package.json": app("ws-apps", { private: true, workspaces: ["apps/*", "packages/*"] }),
  "ws-apps/apps/a/package.json": app("ws-app-a", { private: true }),
  "ws-apps/apps/a/src/auth.ts": PLAN.replace("Plan", "AppAuth"),
  "ws-apps/apps/b/package.json": app("ws-app-b", { private: true }),
  "ws-apps/apps/b/src/keep.ts": "export const keep = 1;",
  "ws-apps/apps/c/package.json": app("ws-app-c", { private: true, dependencies: { "ws-app-a": "workspace:*" } }),
  "ws-apps/apps/c/src/keep.ts": "export const keep = 1;",
  "ws-apps/packages/lib/package.json": app("ws-lib", { private: true, exports: "./dist/index.js" }),
  "ws-apps/packages/lib/src/model.ts": PLAN.replace("Plan", "LibModel"),
  "ws-apps/packages/typings-lib/package.json": app("ws-typings-lib", { private: true, typings: "./dist/index.d.ts" }),
  "ws-apps/packages/typings-lib/src/types.ts": PLAN.replace("Plan", "TypingsModel"),
  "needs/package.json": "{ not json",
  "needs/src/plan.ts": PLAN.replace("Plan", "BrokenPlan"),
});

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
    { name: "a copy in a separate application", filename: at("apps/two/src/copy.ts"), code: PLAN },
    { name: "a copy in a sibling private workspace app without entry points or dependency edge", filename: at("ws-apps/apps/b/src/copy.ts"), code: PLAN.replace("Plan", "AppAuth") },
    { name: "a copy beside a manifest that is not JSON", filename: at("apps/two/src/copy.ts"), code: PLAN.replace("Plan", "BrokenPlan") },
    { name: "a copy in a workspace of a type outside it", filename: at("linked/two/src/copy.ts"), code: PLAN },
    { name: "a copy of a workspace package outside the workspace", filename: at("apps/two/src/copy.ts"), code: PLAN.replace("Plan", "LinkedPlan") },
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
    { filename: at("src/numeric-mismatch.ts"), code: "type NumericUnion = 0x10 | 1 | 2;" },
    { filename: at("src/numeric-missing.ts"), code: "type NumericUnion = 0x10 | 1 | 1;" },
    { filename: at("src/template-union-mismatch.ts"), code: "type TemplateUnion = `bet a` | `alpha`;" },
    { filename: at("src/generic-union-none.ts"), code: 'type GenericUnion = "b" | "a";' },
    { filename: at("src/generic-union-other-param.ts"), code: 'type GenericUnion<U = "x"> = "b" | "a";' },
    { filename: at("src/ambient-union-copy.ts"), code: 'type AmbientUnion = "b" | "a";' },
    { filename: at("src/enum-order-copy.ts"), code: schema('const EnumOrderSchema = z.enum(["b", "a"]);') },
    { filename: at("src/obj-order-copy.ts"), code: "type ObjOrder = { b: number; a: string };" },
    { filename: at("src/iface-order-copy.ts"), code: "interface IfaceOrder { b: number; a: string }" },
    { filename: at("src/nullable-literal-copy.ts"), code: 'type NullableLiteral = null | "a";' },
    { filename: at("src/primitive-union-copy.ts"), code: "type PrimitiveUnion = string | number;" },
    { filename: at("src/single-member-union-copy.ts"), code: "type SingleMemberUnion = { a: string } | null;" },
    { filename: at("src/discriminated-reordered-arms.ts"), code: "type StorageRead = { ok: true; value: null | string } | { error: unknown; ok: false };" },
    { filename: at("src/discriminated-reordered-props.ts"), code: "type StorageRead = { ok: false; error: unknown } | { ok: true; value: null | string };" },
    { filename: at("src/chat-action-different-tag.ts"), code: 'type ChatAction = { type: "a"; id: string } | { type: "c" };' },
  ],
  invalid: [
    { name: "a copy inside one package", filename: at("apps/one/src/copy.ts"), code: PLAN, errors: [{ messageId: "duplicateType" }] },
    { name: "a copy of a listed dependency", filename: at("apps/three/src/copy.ts"), code: PLAN, errors: [{ messageId: "duplicateType" }] },
    { name: "a copy in a dependency of the package that exports the type", filename: at("apps/one/src/copy.ts"), code: PLAN.replace("Plan", "Fee"), errors: [{ messageId: "duplicateType" }] },
    { name: "a copy in another package of the npm workspace", filename: at("linked/two/src/copy.ts"), code: PLAN.replace("Plan", "LinkedPlan"), errors: [{ messageId: "duplicateType" }] },
    { name: "a copy in another package of the pnpm workspace", filename: at("pnpm/two/src/copy.ts"), code: PLAN.replace("Plan", "PnpmPlan"), errors: [{ messageId: "duplicateType" }] },
    { name: "a copy in a private workspace app of a private workspace library exposing exports", filename: at("ws-apps/apps/b/src/copy.ts"), code: PLAN.replace("Plan", "LibModel"), errors: [{ messageId: "duplicateType" }] },
    { name: "a copy in a private workspace app of a private workspace library exposing typings", filename: at("ws-apps/apps/b/src/copy.ts"), code: PLAN.replace("Plan", "TypingsModel"), errors: [{ messageId: "duplicateType" }] },
    { name: "a copy in a private workspace app that explicitly depends on a sibling private app", filename: at("ws-apps/apps/c/src/copy.ts"), code: PLAN.replace("Plan", "AppAuth"), errors: [{ messageId: "duplicateType" }] },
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
    { filename: at("src/reordered-string-copy.ts"), code: "type ReorderedString =\n  | 'é' // unicode\n  | 'b'\n  | 'a'", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/dedup-copy.ts"), code: 'type DedupUnion = "b" | "a" | "a";', errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/numeric-copy.ts"), code: "type NumericUnion = 0x10 | - 1 | 1;", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/bool-copy.ts"), code: "type BoolUnion = false | true;", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/bigint-copy.ts"), code: "type BigIntUnion = -2n | 1n;", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/template-union-copy.ts"), code: "type TemplateUnion = `beta` | `alpha`;", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/mixed-literal-copy.ts"), code: "type MixedLiteral = 1n | true | 1 | '1';", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/generic-union-copy.ts"), code: "type GenericUnion<T = 'x'> = 'b' | 'a';", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/ambient-union-dup.ts"), code: 'declare type AmbientUnion = "b" | "a";', errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/discriminated-copy.ts"), code: "type StorageRead = { error: unknown; ok: false } | { ok: true; value: null | string };", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/generic-step-copy.ts"), code: "type Step<T> = Refused | { ok: true; value: T };", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/chat-action-copy.ts"), code: 'type ChatAction = { type: "a"; id: string } | { type: "b" };', errors: [{ messageId: "duplicateType" }] },
  ],
});
