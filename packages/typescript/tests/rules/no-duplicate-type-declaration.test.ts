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

Object.assign(files, {
  "src/refs/scenario-owner.ts": [
    "export interface ScenarioSummary { id: string; name: string; status: string; }",
    "export interface ScenarioDetail extends ScenarioSummary { greets: boolean; variables: string[]; }",
  ].join("\n"),
  "src/refs/step-owner.ts": [
    "type RefusedStep = { ok: false; reason: string };",
    "export type Outcome<T> = RefusedStep | { ok: true; value: T };",
  ].join("\n"),
  "src/refs/chain-owner.ts": [
    "type ChainLeaf = { code: string };",
    "type ChainMid = { leaf: ChainLeaf };",
    "export interface ChainRoot { id: string; mid: ChainMid; }",
  ].join("\n"),
  "src/refs/recursive-owner.ts": [
    "type NodeTag = 'a' | 'b';",
    "export interface LinkedNode { tag: NodeTag; next?: LinkedNode; }",
  ].join("\n"),
  "src/refs/mutual-owner.ts": [
    "export interface TreeHead { id: string; branches: TreeBranch[]; }",
    "export interface TreeBranch { label: string; child?: TreeHead; }",
  ].join("\n"),
  "src/refs/shadow-owner.ts": [
    "type T = { a: string };",
    "type K = { a: string };",
    "type Item = { a: string };",
    "export type ShadowBox<T> = { value: T; count: number };",
    "export interface MappedHolder<U> { id: string; mapped: { [K in keyof U]: K }; }",
    "export interface InferHolder<U> { id: string; extracted: U extends Array<infer Item> ? Item : never; }",
  ].join("\n"),
  "src/refs/constraint-owner.ts": [
    "interface BoundBase { a: string; }",
    "export interface BoundedBox<T extends BoundBase> { value: T; count: number; }",
  ].join("\n"),
  "src/refs/enum-class-owner.ts": [
    "enum LocalMode { Fast = 1, Slow = 2 }",
    "class LocalClock { now(): number { return 0; } }",
    "export interface RunnerConfig { mode: LocalMode; clock: LocalClock; }",
  ].join("\n"),
  "src/refs/typeof-owner.ts": [
    "const LocalLevels = ['low', 'high'] as const;",
    "type LocalLevel = (typeof LocalLevels)[number];",
    "export interface AlertRule { id: string; level: LocalLevel; }",
  ].join("\n"),
  "src/refs/schema-owner.ts": schema([
    "const SubItemSchema = z.object({ id: z.string() });",
    "export const ContainerSchema = z.object({ items: z.array(SubItemSchema), total: z.number() });",
  ].join("\n")),
  "src/refs/local-export-owner.ts": [
    "export interface SharedBadge { label: string; }",
    "export interface ProfileCard { id: string; badge: SharedBadge; }",
  ].join("\n"),
  "src/refs/other-badge.ts": "export interface SharedBadge { color: number; }",
  "src/refs/shared-user.ts": "export interface SharedUser { id: string; name: string; }",
  "src/refs/dir-a/local-item.ts": "export interface LocalItem { a: string; }",
  "src/refs/dir-b/local-item.ts": "export interface LocalItem { b: number; }",
  "src/refs/dir-a/user-card.ts": [
    "import type { SharedUser } from '../shared-user';",
    "export interface UserCard { id: string; user: SharedUser; }",
  ].join("\n"),
  "src/refs/dir-a/item-holder.ts": [
    "import type { LocalItem } from './local-item';",
    "export interface ItemHolder { id: string; item: LocalItem; }",
  ].join("\n"),
  "src/refs/aliased-mod.ts": [
    "export interface FooItem { a: string; }",
    "export interface BarItem { b: number; }",
    "export default interface DefaultItem { c: boolean; }",
  ].join("\n"),
  "src/refs/alias-import-owner.ts": [
    "import type { FooItem as ImportedItem } from './aliased-mod';",
    "export interface AliasedCarrier { id: string; item: ImportedItem; }",
  ].join("\n"),
  "src/refs/default-import-owner.ts": [
    "import type DefaultItem from './aliased-mod';",
    "export interface DefaultCarrier { id: string; item: DefaultItem; }",
  ].join("\n"),
  "src/refs/ns-import-owner.ts": [
    "import * as ns from './dir-a/local-item';",
    "export interface NsCarrier { id: string; item: ns.LocalItem; }",
  ].join("\n"),
  "src/refs/merged-owner.ts": [
    "export interface MergedShape { id: string; name: string; }",
    "export interface MergedShape { extra: boolean; }",
  ].join("\n"),
  "src/refs/dir-a/inline-import-owner.ts": [
    "export interface InlineImportHolder { id: string; item: import('./local-item').LocalItem; }",
  ].join("\n"),
  "src/refs/declare-fn-owner.ts": [
    "declare function makeThing(): { a: string };",
    "export interface ThingHolder { id: string; factory: typeof makeThing; }",
  ].join("\n"),
  "src/refs/abstract-method-owner.ts": [
    "type T = { a: string };",
    "const x = 1;",
    "abstract class AbstractWorker { abstract run<T>(x: T): T; }",
    "export interface WorkerBox { id: string; worker: AbstractWorker; }",
  ].join("\n"),
  "src/refs/declare-global-owner.ts": [
    "declare global { interface GlobalProbe { a: string; } }",
    "export interface GlobalHolder { id: string; ref: typeof global; }",
  ].join("\n"),
  "src/refs/enum-sibling-owner.ts": [
    "const Read = 10;",
    "enum AccessFlags { Read = 1, Write = 2, Both = Read | Write }",
    "export interface FlagHolder { id: string; flags: AccessFlags; }",
  ].join("\n"),
  "src/refs/static-block-owner.ts": [
    "const seed = 10;",
    "class SeededService { static { const seed = 1; void seed; } }",
    "export interface ServiceBox { id: string; service: SeededService; }",
  ].join("\n"),
  "src/refs/nested-ns-owner.ts": [
    "type Inner = { a: string };",
    "type Ref = { a: string };",
    "const init = 10;",
    "namespace OuterNs { export namespace Inner { export type V = string; } import Ref = Inner.V; declare function init(): Ref; export const value: ReturnType<typeof init> = ''; }",
    "export interface NsBox { id: string; ns: typeof OuterNs; }",
  ].join("\n"),
  "src/refs/callable-typeof-owner.ts": [
    "const x = 10;",
    "export interface EchoSignature { id: string; run: (x: number) => typeof x; }",
  ].join("\n"),
  "shared.ts": "export interface RootShared { id: string; }",
  "src/refs/root-alias-owner.ts": [
    "import type { RootShared } from '../../shared';",
    "export interface RootAliasHolder { id: string; shared: RootShared; }",
  ].join("\n"),
  "src/refs/missing-alias-owner.ts": [
    "import type { UseCase } from '@/lib/use-cases';",
    "export interface MissingAliasHolder { id: string; useCase: UseCase; }",
  ].join("\n"),
});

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
    {
      name: "divergent local extends base interface",
      filename: at("src/refs/scenario-divergent.ts"),
      code: "export interface ScenarioSummary { id: string; name: string; platformUrl: string; status: string; }\nexport interface ScenarioDetail extends ScenarioSummary { greets: boolean; variables: string[]; }",
    },
    {
      name: "divergent local type alias in discriminated union",
      filename: at("src/refs/step-divergent.ts"),
      code: "type RefusedStep = { ok: false; code: number };\nexport type Outcome<T> = RefusedStep | { ok: true; value: T };",
    },
    {
      name: "transitive divergence across three local types",
      filename: at("src/refs/chain-divergent.ts"),
      code: "type ChainLeaf = { code: number };\ntype ChainMid = { leaf: ChainLeaf };\nexport interface ChainRoot { id: string; mid: ChainMid; }",
    },
    {
      name: "divergent self-recursive type via referenced local tag",
      filename: at("src/refs/recursive-divergent.ts"),
      code: "type NodeTag = 'a' | 'c';\nexport interface LinkedNode { tag: NodeTag; next?: LinkedNode; }",
    },
    {
      name: "divergent mutually recursive types",
      filename: at("src/refs/mutual-divergent.ts"),
      code: "export interface TreeHead { id: string; branches: TreeBranch[]; }\nexport interface TreeBranch { weight: number; child?: TreeHead; }",
    },
    {
      name: "divergent local type referenced in type parameter constraint",
      filename: at("src/refs/constraint-divergent.ts"),
      code: "interface BoundBase { b: number; }\nexport interface BoundedBox<T extends BoundBase> { value: T; count: number; }",
    },
    {
      name: "divergent local enum and class referenced by interface",
      filename: at("src/refs/enum-class-divergent.ts"),
      code: "enum LocalMode { Fast = 1, Medium = 2 }\nclass LocalClock { now(): number { return 1; } }\nexport interface RunnerConfig { mode: LocalMode; clock: LocalClock; }",
    },
    {
      name: "divergent const referenced through typeof type alias",
      filename: at("src/refs/typeof-divergent.ts"),
      code: "const LocalLevels = ['low', 'critical'] as const;\ntype LocalLevel = (typeof LocalLevels)[number];\nexport interface AlertRule { id: string; level: LocalLevel; }",
    },
    {
      name: "divergent local sub-schema referenced by Zod schema",
      filename: at("src/refs/schema-divergent.ts"),
      code: schema("const SubItemSchema = z.object({ count: z.number() });\nexport const ContainerSchema = z.object({ items: z.array(SubItemSchema), total: z.number() });"),
    },
    {
      name: "local declaration in owner vs imported from a different module",
      filename: at("src/refs/profile-other-import.ts"),
      code: "import type { SharedBadge } from './other-badge';\nexport interface ProfileCard { id: string; badge: SharedBadge; }",
    },
    {
      name: "local declaration in owner vs unbound reference in peer",
      filename: at("src/refs/profile-unbound.ts"),
      code: "export interface ProfileCard { id: string; badge: SharedBadge; }",
    },
    {
      name: "same relative import specifier resolving to different directories",
      filename: at("src/refs/dir-b/item-holder.ts"),
      code: "import type { LocalItem } from './local-item';\nexport interface ItemHolder { id: string; item: LocalItem; }",
    },
    {
      name: "imports of same local name from two different modules",
      filename: at("src/refs/dir-a/user-card-other.ts"),
      code: "import type { SharedBadge as SharedUser } from '../other-badge';\nexport interface UserCard { id: string; user: SharedUser; }",
    },
    {
      name: "same-module aliased imports with different imported names",
      filename: at("src/refs/alias-import-divergent.ts"),
      code: "import type { BarItem as ImportedItem } from './aliased-mod';\nexport interface AliasedCarrier { id: string; item: ImportedItem; }",
    },
    {
      name: "default import vs named import from the same module",
      filename: at("src/refs/default-import-divergent.ts"),
      code: "import type { DefaultItem } from './aliased-mod';\nexport interface DefaultCarrier { id: string; item: DefaultItem; }",
    },
    {
      name: "namespace imports from two different modules",
      filename: at("src/refs/ns-import-divergent.ts"),
      code: "import * as ns from './dir-b/local-item';\nexport interface NsCarrier { id: string; item: ns.LocalItem; }",
    },
    {
      name: "single interface vs declaration-merged interface in owner",
      filename: at("src/refs/merged-single.ts"),
      code: "export interface MergedShape { id: string; name: string; }",
    },
    {
      name: "inline TSImportType relative specifier resolving to different directories",
      filename: at("src/refs/dir-b/inline-import-copy.ts"),
      code: "export interface InlineImportHolder { id: string; item: import('./local-item').LocalItem; }",
    },
    {
      name: "divergent declare function referenced via typeof",
      filename: at("src/refs/declare-fn-divergent.ts"),
      code: "declare function makeThing(): { b: number };\nexport interface ThingHolder { id: string; factory: typeof makeThing; }",
    },
    {
      name: "distinct non-existent @/ alias specifiers remain distinct",
      filename: at("src/refs/missing-alias-other.ts"),
      code: "import type { UseCase } from '@/lib/sd/use-cases';\nexport interface MissingAliasHolder { id: string; useCase: UseCase; }",
    },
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
    {
      name: "matching local extends base interface still reports both declarations",
      filename: at("src/refs/scenario-matching.ts"),
      code: "export interface ScenarioSummary { id: string; name: string; status: string; }\nexport interface ScenarioDetail extends ScenarioSummary { greets: boolean; variables: string[]; }",
      errors: [{ messageId: "duplicateType" }, { messageId: "duplicateType" }],
    },
    {
      name: "matching local union arm still reports",
      filename: at("src/refs/step-matching.ts"),
      code: "type RefusedStep = { ok: false; reason: string };\nexport type Outcome<T> = RefusedStep | { ok: true; value: T };",
      errors: [{ messageId: "duplicateType" }, { messageId: "duplicateType" }],
    },
    {
      name: "matching self-recursive interface reports without looping",
      filename: at("src/refs/recursive-matching.ts"),
      code: "type NodeTag = 'b' | 'a';\nexport interface LinkedNode { tag: NodeTag; next?: LinkedNode; }",
      errors: [{ messageId: "duplicateType" }, { messageId: "duplicateType" }],
    },
    {
      name: "matching mutually recursive interfaces report without looping",
      filename: at("src/refs/mutual-matching.ts"),
      code: "export interface TreeHead { id: string; branches: TreeBranch[]; }\nexport interface TreeBranch { label: string; child?: TreeHead; }",
      errors: [{ messageId: "duplicateType" }, { messageId: "duplicateType" }],
    },
    {
      name: "type parameters, mapped keys and infer parameters shadow divergent local types",
      filename: at("src/refs/shadow-matching.ts"),
      code: [
        "type T = { b: number };",
        "type K = { b: number };",
        "type Item = { b: number };",
        "export type ShadowBox<T> = { value: T; count: number };",
        "export interface MappedHolder<U> { id: string; mapped: { [K in keyof U]: K }; }",
        "export interface InferHolder<U> { id: string; extracted: U extends Array<infer Item> ? Item : never; }",
      ].join("\n"),
      errors: [{ messageId: "duplicateType" }, { messageId: "duplicateType" }, { messageId: "duplicateType" }],
    },
    {
      name: "matching typeof const reference still reports",
      filename: at("src/refs/typeof-matching.ts"),
      code: "const LocalLevels = ['low', 'high'] as const;\ntype LocalLevel = (typeof LocalLevels)[number];\nexport interface AlertRule { id: string; level: LocalLevel; }",
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "matching local sub-schema in Zod schema still reports",
      filename: at("src/refs/schema-matching.ts"),
      code: schema("const SubItemSchema = z.object({ id: z.string() });\nexport const ContainerSchema = z.object({ items: z.array(SubItemSchema), total: z.number() });"),
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "referenced type imported directly from the owner file still reports",
      filename: at("src/refs/profile-owner-import.ts"),
      code: "import type { SharedBadge } from './local-export-owner.js';\nexport interface ProfileCard { id: string; badge: SharedBadge; }",
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "different relative paths resolving to the same imported module still report",
      filename: at("src/refs/dir-a/nested/user-card-copy.ts"),
      code: "import { SharedUser } from '../../shared-user.js';\nexport interface UserCard { id: string; user: SharedUser; }",
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "namespace imports from the same module still report",
      filename: at("src/refs/ns-import-matching.ts"),
      code: "import * as ns from './dir-a/local-item.js';\nexport interface NsCarrier { id: string; item: ns.LocalItem; }",
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "inline TSImportType resolving to the same directory still reports",
      filename: at("src/refs/dir-a/inline-import-copy.ts"),
      code: "export interface InlineImportHolder { id: string; item: import('./local-item').LocalItem; }",
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "abstract method type parameters and params do not leak outer bindings",
      filename: at("src/refs/abstract-method-matching.ts"),
      code: "type T = { b: number };\nconst x = 2;\nabstract class AbstractWorker { abstract run<T>(x: T): T; }\nexport interface WorkerBox { id: string; worker: AbstractWorker; }",
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "declare global does not pollute module scope with a local global binding",
      filename: at("src/refs/declare-global-matching.ts"),
      code: "export interface GlobalHolder { id: string; ref: typeof global; }",
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "self-referencing enum members shadow outer values of the same name",
      filename: at("src/refs/enum-sibling-matching.ts"),
      code: "const Read = 20;\nenum AccessFlags { Read = 1, Write = 2, Both = Read | Write }\nexport interface FlagHolder { id: string; flags: AccessFlags; }",
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "class static block shadows outer values of the same name",
      filename: at("src/refs/static-block-matching.ts"),
      code: "const seed = 20;\nclass SeededService { static { const seed = 1; void seed; } }\nexport interface ServiceBox { id: string; service: SeededService; }",
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "nested namespace, import equals and declare function shadow outer bindings",
      filename: at("src/refs/nested-ns-matching.ts"),
      code: "type Inner = { b: number };\ntype Ref = { b: number };\nconst init = 20;\nnamespace OuterNs { export namespace Inner { export type V = string; } import Ref = Inner.V; declare function init(): Ref; export const value: ReturnType<typeof init> = ''; }\nexport interface NsBox { id: string; ns: typeof OuterNs; }",
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "callable signature parameter shadows outer value in typeof return type",
      filename: at("src/refs/callable-typeof-matching.ts"),
      code: "const x = 20;\nexport interface EchoSignature { id: string; run: (x: number) => typeof x; }",
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "root @/ alias matching a relative import to the same file still reports",
      filename: at("src/refs/root-alias-copy.ts"),
      code: "import type { RootShared } from '@/shared';\nexport interface RootAliasHolder { id: string; shared: RootShared; }",
      errors: [{ messageId: "duplicateType" }],
    },
    {
      name: "src-rooted @/ alias matching a relative import to the same file still reports",
      filename: at("src/refs/dir-b/user-card-alias.ts"),
      code: "import type { SharedUser } from '@/refs/shared-user';\nexport interface UserCard { id: string; user: SharedUser; }",
      errors: [{ messageId: "duplicateType" }],
    },
  ],
});
