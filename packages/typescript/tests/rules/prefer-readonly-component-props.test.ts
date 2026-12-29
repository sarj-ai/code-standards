import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-readonly-component-props.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

function buttonSource(annotation: string, prefix = "", typeParameters = ""): string {
  return `${prefix}function Button${typeParameters}({ label }: ${annotation}) { return <div>{label}</div>; }\nexport const view = <Button label="ok" />;`;
}

function managedJsxGenerator(annotation: string): string {
  return [
    "declare global { namespace JSX {",
    "  interface Element {}",
    "  interface IntrinsicElements { div: {} }",
    "  type LibraryManagedAttributes<C, P> = P & { capture: P };",
    "} }",
    `function Button({ label }: ${annotation}) { return <div>{label}</div>; }`,
    'export function* expose() { return <Button label="ok" capture={yield 0} />; }',
  ].join("\n");
}

function managedJsxWithUnwrap(annotation: string): string {
  return [
    "type Unwrap<P> = P extends Readonly<infer T> ? T : never;",
    "declare global { namespace JSX {",
    "  interface Element {}",
    "  interface IntrinsicElements { div: { children?: unknown } }",
    "  type LibraryManagedAttributes<C, P> = P & { capture: (input: Unwrap<P>) => void };",
    "} }",
    `function Button({ label }: ${annotation}) { return <div>{label}</div>; }`,
    'export const view = <Button label="ok" count={0} capture={p => { p.label = "new"; }} />;',
  ].join("\n");
}

function managedJsxWithConditional(annotation: string, namespace: "global" | "react" | "shadowed-react" = "global"): string {
  return [
    "type Check<P> = [P, { marker: string }] extends [Readonly<infer T>, infer T] ? true : false;",
    namespace === "global" ? "declare global { namespace JSX {" : "declare global { namespace React { namespace JSX {",
    "  interface Element {}",
    "  interface IntrinsicElements { div: { children?: unknown } }",
    "  type LibraryManagedAttributes<C, P> = P & { checked: Check<P> };",
    namespace === "global" ? "} }" : "} } }",
    namespace === "shadowed-react" ? "const React = 0;" : "",
    `function Button({ label }: ${annotation}) { return <div>{label}</div>; }`,
    'export const view = <Button label="ok" checked={false} />;',
  ].join("\n");
}

function componentWithContextualDefault(annotation: string): string {
  return [
    "type Check<P> = [P, { marker: string }] extends [Readonly<infer T>, infer T] ? true : false;",
    "declare function defaults<P>(inspect: (props: P) => void): P;",
    `function Button({ label }: ${annotation} = defaults(props => {`,
    "  const checked: Check<typeof props> = false;",
    "  void checked;",
    "})) { return <div>{label}</div>; }",
    'export const view = <Button label="ok" />;',
  ].join("\n");
}

function jsxWithPolymorphicIntrinsicAttributes(annotation: string): string {
  return [
    "declare global { namespace JSX {",
    "  interface Element {}",
    "  interface IntrinsicElements { div: { children?: unknown } }",
    "  interface IntrinsicAttributes { capture?(props: this): void }",
    "} }",
    `function Button({ label }: ${annotation}) { return <div>{label}</div>; }`,
    'export const view = <Button label="ok" capture={props => { props.label.toUpperCase(); }} />;',
  ].join("\n");
}

ruleTester().run("prefer-readonly-component-props", rule, withDefaults({ filename: "src/button.tsx" }, {
  valid: [
    {
      name: "respects shadowed props in JSX components too",
      code: 'interface Input { draft: string } function Tag<Input extends { title: string }>(p: Input) { return <span>{p.title}</span>; }',
    },
    {
      name: "does not collect a same-named interface for a component type parameter",
      code: 'import { useRender } from "@base-ui/react/use-render"; interface Input { draft: string } function Tag<Input extends { title: string }>(p: Input) { return useRender({ props: p }); }',
    },
    {
      name: "allows readonly props on a Base UI component",
      code: 'import { useRender } from "@base-ui/react/use-render"; function Tag(p: { readonly title: string }) { return useRender({ props: p }); }',
    },
    {
      name: "ignores a different library's useRender",
      code: 'import { useRender } from "./renderer"; function Builder(p: { title: string }) { return useRender(p); }',
    },
    {
      name: "ignores a shadowed hook and a nested return",
      code: [
        'import { useRender } from "@base-ui/react/use-render";',
        "function Builder(p: { title: string }, useRender: Function) { return useRender(p); }",
        "function Factory(p: { title: string }) { return () => { return useRender({ props: p }); }; }",
      ].join("\n"),
    },
    {
      name: "requires the hook result to be returned by the component",
      code: 'import { useRender } from "@base-ui/react/use-render"; function Build(p: { n: number }) { const element = useRender({}); return { element, n: p.n }; }',
    },
    {
      name: "accepts exported interface with readonly props",
      code: "export interface ButtonProps { readonly label: string; readonly onClick?: () => void; }",
    },
    {
      name: "accepts Readonly-wrapped exported Props type",
      code: "export type ButtonProps = Readonly<{ label: string; disabled?: boolean }>;",
    },
    {
      name: "accepts Readonly-wrapped exported intersection and union Props types",
      filename: "src/notice.tsx",
      code: 'export type NoticeProps = Readonly<({ email: string; kind: "named" } | { kind: "anon" }) & { urgent: boolean }>;',
    },
    {
      name: "accepts Readonly-wrapped component parameter type",
      filename: "src/card.tsx",
      code: "interface CardInput { title: string; } export function Card(props: Readonly<CardInput>) { return <div>{props.title}</div>; }",
    },
    {
      name: "accepts Readonly-wrapped React.FC, forwardRef, and readonly memo components",
      filename: "src/wrappers.tsx",
      code: [
        "interface AlertInput { message: string; }",
        "export const Alert: React.FC<Readonly<AlertInput>> = ({ message }) => <div>{message}</div>;",
        "export const Box = React.forwardRef<HTMLDivElement, Readonly<{ title: string }>>(({ title }, ref) => <div ref={ref}>{title}</div>);",
        "export const Row = memo(function Row({ readonlyFlag }: { readonly readonlyFlag: boolean }) { return <span>{String(readonlyFlag)}</span>; });",
      ].join("\n"),
    },
    {
      name: "accepts Readonly-wrapped PropsWithChildren",
      filename: "src/page.tsx",
      code: "export type PageProps = Readonly<PropsWithChildren<{ title: string }>>;",
    },
    {
      name: "accepts partial Readonly intersection when non-Readonly branches are readonly",
      filename: "src/panel.tsx",
      code: "export type PanelProps = Readonly<{ a: string }> & { readonly b: number };",
    },
    {
      name: "ignores ambient declare module and declare interface Props declarations",
      filename: "src/ambient.ts",
      code: 'declare module "pkg" { export interface FooProps { label: string; } }\ndeclare interface BarProps { count: number; }',
    },
    {
      name: "ignores non-Props non-component interfaces",
      filename: "src/state.ts",
      code: "export interface MutableCounter { count: number; }",
    },
    {
      name: "ignores plain JavaScript and JSX files",
      filename: "src/legacy.jsx",
      code: "export function Legacy({ label }) { return <span>{label}</span>; }",
    },
    {
      name: "ignores TypeScript non-JSX files without exported Props",
      filename: "src/helpers.ts",
      code: "interface InternalProps { value: string; } export function useValue(input: InternalProps) { return input.value; }",
    },
    {
      name: "skips method signatures and computed property keys",
      filename: "src/actions.tsx",
      code: 'const KEY = "extra"; export interface ActionProps { onClick(): void; [KEY]: string; }',
    },
    {
      name: "ignores non-JSX PascalCase function with mutable object parameter",
      filename: "src/factory.tsx",
      code: "export function Builder(config: { retries: number }) { return config.retries; }",
    },
    {
      name: "skips test files",
      filename: "src/button.test.tsx",
      code: "export interface ButtonProps { label: string; }",
    },
  ],
  invalid: [
    {
      name: "reports inline JSX props without fixing through a direct computed write",
      code: 'export function Tag(p: { title: string; id: string }) { for (const k of ["title", "id"] as const) p[k] = ""; return <span>{p.title}</span>; }',
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "reports inline JSX props without fixing through chained const and reassigned let aliases",
      code: [
        'export function ConstAlias(p: { title: string; id: string }) { const a = p; const b = a; for (const k of ["title", "id"] as const) b[k] = ""; return <span>{p.title}</span>; }',
        'export function LetAlias(p: { title: string; id: string }) { let alias; alias = p; for (const k of ["title", "id"] as const) alias[k] = ""; return <span>{p.title}</span>; }',
      ].join("\n"),
      output: null,
      errors: [
        { messageId: "mutableComponentProp" },
        { messageId: "mutableComponentProp" },
        { messageId: "mutableComponentProp" },
        { messageId: "mutableComponentProp" },
      ],
    },
    {
      name: "reports inline JSX props without fixing through typeof copy, structuredClone, conditional, and array element writes",
      code: [
        'export function CopyTag(p: { title: string; id: string }) { const copy: typeof p = { ...p }; for (const k of ["title", "id"] as const) copy[k] = ""; return <span>{copy.title}</span>; }',
        'export function CloneTag(p: { title: string; id: string }) { const copy = structuredClone(p); for (const k of ["title", "id"] as const) copy[k] = ""; return <span>{copy.title}</span>; }',
        'export function CondTag(p: { title: string; id: string }) { const target = Math.random() > 0 ? p : p; for (const k of ["title", "id"] as const) target[k] = ""; return <span>{p.title}</span>; }',
        'export function ArrTag(p: { title: string; id: string }) { const items = [p]; for (const item of items) { for (const k of ["title", "id"] as const) item[k] = ""; } return <span>{p.title}</span>; }',
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 8 }, () => ({ messageId: "mutableComponentProp" })),
    },
    {
      name: "reports FC, forwardRef, default-param, rest-param, this-param, and param-default JSX props without fixing through computed writes",
      code: [
        'export const FcTag: React.FC<{ title: string; id: string }> = (p) => { for (const k of ["title", "id"] as const) p[k] = ""; return <span>{p.title}</span>; };',
        'export const FcThis: React.FC<{ title: string; id: string }> = function (this: void, p) { for (const k of ["title", "id"] as const) p[k] = ""; return <span>{p.title}</span>; };',
        'export const RefTag = React.forwardRef<HTMLSpanElement, { title: string; id: string }>((p, ref) => { for (const k of ["title", "id"] as const) p[k] = ""; return <span ref={ref}>{p.title}</span>; });',
        'export function DefTag(p: { title: string; id: string } = { title: "", id: "" }) { for (const k of ["title", "id"] as const) p[k] = ""; return <span>{p.title}</span>; }',
        'export const RestTag: React.FC<{ title: string; id: string }> = (...args) => { const [p] = args; for (const k of ["title", "id"] as const) p[k] = ""; return <span>{p.title}</span>; };',
        'export const RestDestruct: React.FC<{ title: string; id: string }> = (...[p]) => { for (const k of ["title", "id"] as const) p[k] = ""; return <span>{p.title}</span>; };',
        'export function ParamDefaultWrite(p: { title: string; id: string }, _ = (() => { for (const k of ["title", "id"] as const) p[k] = ""; })()) { return <span>{p.title}</span>; }',
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 14 }, () => ({ messageId: "mutableComponentProp" })),
    },
    {
      name: "reports inline JSX and useRender props without fixing through widened keys, destructured aliases, callbacks, and pre-declared for-of targets",
      code: [
        'import { useRender } from "@base-ui/react/use-render";',
        'export function WidenedConst(p: { title: string; id: string }) { const k = "title" as keyof typeof p; p[k] = ""; return <span>{p.title}</span>; }',
        'export function WidenedInline(p: { title: string; id: string }) { p["title" as keyof typeof p] = ""; return <span>{p.title}</span>; }',
        'export function RenderDestruct(p: { title: string; id: string }) { const [item] = [p]; for (const k of ["title", "id"] as const) item[k] = ""; return useRender({ props: p }); }',
        'export function RenderCallback(p: { title: string; id: string }) { [p].forEach((item) => { for (const k of ["title", "id"] as const) item[k] = ""; }); return useRender({ props: p }); }',
        'export function PredeclaredLoop(p: { title: string; id: string }) { const items = [p]; let item; for (item of items) { for (const k of ["title", "id"] as const) item[k] = ""; } return <span>{p.title}</span>; }',
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 10 }, () => ({ messageId: "mutableComponentProp" })),
    },
    {
      name: "handles self-referential array cycles without overflowing the call stack",
      code: [
        'export interface BoxProps { title: string }',
        'export function LoopComponent(p: { title: string }) { let arr: Record<string, number>[] = [{}]; arr = [arr[0]!]; arr[0]![p.title] = 1; return <span>{p.title}</span>; }',
      ].join("\n"),
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "reports named JSX props without fixing through an unannotated local alias",
      code: 'interface AliasInput { title: string; id: string } export function AliasLabel(p: AliasInput) { const alias = p; for (const k of ["title", "id"] as const) alias[k] = ""; return <span>{p.title}</span>; }',
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "reports named React.FC props without fixing through a direct computed write",
      code: 'interface FcInput { title: string; id: string } export const FcLabel: React.FC<FcInput> = (p) => { for (const k of ["title", "id"] as const) p[k] = ""; return <span>{p.title}</span>; };',
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "reports exported props without fixing when a Pick-derived interface is written by key",
      code: 'export interface BaseProps { title: string; id: string; extra: number } interface Sub extends Pick<BaseProps, "title" | "id"> {} export function mutate(s: Sub) { for (const k of ["title", "id"] as const) s[k] = ""; }',
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "reports exported props without fixing when readonly array elements are written by key",
      code: 'export interface RowProps { title: string; id: string } export function mutate(rows: readonly RowProps[], i: number) { for (const k of ["title", "id"] as const) rows[i]![k] = ""; }',
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "reports exported props without fixing when a generic subtype is written by key",
      code: 'export interface RowProps { title: string; id: string } export function copy<T extends RowProps>(dst: T, src: T) { for (const k of ["title", "id"] as const) dst[k] = src[k]; }',
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "reports inline and named props without fixing through numeric const keys",
      code: [
        'export function NumTag(p: { 0: string; id: string }) { const k = 0; p[k] = ""; return <span>{p[0]}</span>; }',
        'export interface NumProps { 0?: string; id: string } export function del(p: NumProps) { const k = 0; delete p[k]; }',
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 4 }, () => ({ messageId: "mutableComponentProp" })),
    },
    {
      name: "reports exported props without fixing through generic type aliases",
      code: 'export interface BoxProps { title: string; id: string } type Identity<T> = T; export function mutate(x: Identity<BoxProps>) { for (const k of ["title", "id"] as const) x[k] = ""; }',
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "reports exported props without fixing through class-property indexed aliases",
      code: 'export interface BoxProps { title: string; id: string } class Holder { props!: BoxProps; } type Draft = Holder["props"]; export function mutate(d: Draft) { for (const k of ["title", "id"] as const) d[k] = ""; }',
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "reports exported props without fixing through namespace type aliases",
      code: 'export interface BoxProps { title: string; id: string } namespace N { export type Alias = BoxProps; } type Draft = N.Alias; export function mutate(d: Draft) { for (const k of ["title", "id"] as const) d[k] = ""; }',
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "reports exported props without fixing when a local or imported type guard, assertion, or instanceof narrows a Record",
      code: [
        'import { isBox, assertBox } from "./guards";',
        'export interface BoxProps { title: string; id: string }',
        'export function mutate(x: Record<string, unknown>, y: Record<string, unknown>, Ctor: new () => BoxProps) {',
        '  if (isBox(x)) { for (const k of ["title", "id"] as const) x[k] = ""; }',
        '  assertBox(y);',
        '  if (y instanceof Ctor) { for (const k of ["title", "id"] as const) y[k] = ""; }',
        '}',
      ].join("\n"),
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "reports props without fixing when a method assertion narrows a local interface or a guard narrows a props parameter",
      code: [
        'export interface BoxProps { title: string; id: string }',
        'interface Draft { assertBox(): asserts this is BoxProps; a: string; }',
        'export function mutateDraft(d: Draft) { d.assertBox(); for (const k of ["title", "id"] as const) d[k] = ""; }',
        'declare function isReadonlyNested(x: unknown): x is { nested: Parameters<typeof Comp>[0] };',
        'export function Comp(p: { title: string; nested: Record<string, unknown> }) { if (isReadonlyNested(p)) { for (const k of ["title"] as const) p.nested[k] = ""; } return <span>{p.title}</span>; }',
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 4 }, () => ({ messageId: "mutableComponentProp" })),
    },
    {
      name: "reports inline props without fixing when a higher-order helper or component return leaks them to a file-scope computed write",
      code: [
        'function withProps<P>(comp: (p: P) => unknown, fn: (p: P) => void) { void comp; void fn; }',
        'export function Tag(p: { title: string; id: string }) { return <span>{p.title}</span>; }',
        'withProps(Tag, (x) => { for (const k of ["title", "id"] as const) x[k] = ""; });',
      ].join("\n"),
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "reports generic spread copies and generic rest patterns without fixing",
      code: [
        'export function SpreadGeneric<T extends object>(p: T & { title: string; id: string }) { const copy = { ...p }; for (const k of ["title", "id"] as const) copy[k] = ""; return <span>{copy.title}</span>; }',
        'export function RestGeneric<T>({ a, ...rest }: T & { a: string; title: string; id: string }) { for (const k of ["title", "id"] as const) rest[k] = "" as never; return <span>{a}{rest.title}</span>; }',
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 5 }, () => ({ messageId: "mutableComponentProp" })),
    },
    {
      name: "reports inline props without fixing when Parameters/ThisParameterType or a helper writes them by key",
      code: [
        'type CompProps = Parameters<typeof Comp>[0]; export function Comp(p: { title: string; id: string; self?: CompProps }) { if (p.self) { for (const k of ["title", "id"] as const) p.self[k] = ""; } return <span>{p.title}</span>; }',
        'export function ThisTag(this: { title: string; id: string }, p: { self: ThisParameterType<typeof ThisTag> }) { for (const k of ["title", "id"] as const) p.self[k] = ""; return <span>{this.title}</span>; }',
        'function mutateInline(x: Parameters<typeof HelperTag>[0]) { for (const k of ["title", "id"] as const) x[k] = ""; } export function HelperTag(p: { title: string; id: string }) { mutateInline(p); return <span>{p.title}</span>; }',
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 7 }, () => ({ messageId: "mutableComponentProp" })),
    },
    {
      name: "withholds Readonly wrapper suggestion when a destructured component has an unprovable dynamic write",
      options: [{ fixStyle: "private-wrapper" }],
      code: [
        "function Button({ label }: {",
        "  label: string;",
        "}, target: Record<string, string> | { label: string }, k: \"label\") {",
        "  target[k] = \"\";",
        "  return <button>{label}</button>;",
        "}",
        'export const view = <Button label="ok" target={{ label: "" }} k="label" />;',
      ].join("\n"),
      output: null,
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "fixes exported and inline props beside computed writes to an unrelated plain top-level interface",
      code: [
        'export interface BoxProps { title: string }',
        'export function Inline(p: { title: string }, d: Draft, k: keyof Draft) { d[k] = "z"; return <span>{p.title}</span>; }',
        'interface Draft { a: string }',
      ].join("\n"),
      output: [
        'export interface BoxProps { readonly title: string }',
        'export function Inline(p: { readonly title: string }, d: Draft, k: keyof Draft) { d[k] = "z"; return <span>{p.title}</span>; }',
        'interface Draft { a: string }',
      ].join("\n"),
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "fixes inline JSX and useRender props beside unrelated computed writes, shadowed params, shallow container writes, and plain rest copies",
      code: [
        'import { useRender } from "@base-ui/react/use-render";',
        'export function JsxCounts(p: { title: string; id: string }) { const counts: Record<string, number> = {}; counts[p.title] = 1; return <span>{p.title}</span>; }',
        'export function RenderCounts(p: { title: string; id: string }) { const counts = {} as Record<string, number>; counts[p.title] = 1; return useRender({ props: p }); }',
        'export function Shadowed(p: { title: string }, k: string) { const bump = (p: Record<string, number>) => { p[k] = 1; }; bump({}); return <span>{p.title}</span>; }',
        'export function PlainLocal(p: { title: string; id: string }, i: number) { const obj = { a: 1, b: 2 }; for (const k of ["a", "b"] as const) obj[k] = 3; const list = [0]; list[i] = 1; return <span>{p.title}</span>; }',
        'export function RestCopy({ a, ...rest }: { a: string; title: string; id: string }) { for (const k of ["title", "id"] as const) rest[k] = ""; return <span>{a}{rest.title}</span>; }',
        'export function NestedWrite(p: { nested: Record<string, number> }, k: string) { p.nested[k] = 1; return <span>{p.nested[k]}</span>; }',
        'export function CyclicOther(p: { title: string }) { let a: Record<string, string> = {}; let b = a; a = b; a[p.title] = ""; return <span>{p.title}</span>; }',
      ].join("\n"),
      output: [
        'import { useRender } from "@base-ui/react/use-render";',
        'export function JsxCounts(p: { readonly title: string; readonly id: string }) { const counts: Record<string, number> = {}; counts[p.title] = 1; return <span>{p.title}</span>; }',
        'export function RenderCounts(p: { readonly title: string; readonly id: string }) { const counts = {} as Record<string, number>; counts[p.title] = 1; return useRender({ props: p }); }',
        'export function Shadowed(p: { readonly title: string }, k: string) { const bump = (p: Record<string, number>) => { p[k] = 1; }; bump({}); return <span>{p.title}</span>; }',
        'export function PlainLocal(p: { readonly title: string; readonly id: string }, i: number) { const obj = { a: 1, b: 2 }; for (const k of ["a", "b"] as const) obj[k] = 3; const list = [0]; list[i] = 1; return <span>{p.title}</span>; }',
        'export function RestCopy({ a, ...rest }: { readonly a: string; readonly title: string; readonly id: string }) { for (const k of ["title", "id"] as const) rest[k] = ""; return <span>{a}{rest.title}</span>; }',
        'export function NestedWrite(p: { readonly nested: Record<string, number> }, k: string) { p.nested[k] = 1; return <span>{p.nested[k]}</span>; }',
        'export function CyclicOther(p: { readonly title: string }) { let a: Record<string, string> = {}; let b = a; a = b; a[p.title] = ""; return <span>{p.title}</span>; }',
      ].join("\n"),
      errors: Array.from({ length: 12 }, () => ({ messageId: "mutableComponentProp" })),
    },
    {
      name: "reports inline props without fixing through a computed write",
      code: 'import { useRender } from "@base-ui/react/use-render"; function Tag(p: { title: string; id: string }) { for (const k of ["title", "id"] as const) p[k] = ""; return useRender({ props: p }); }',
      output: null,
      errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }],
    },
    {
      name: "keeps a shared input mutable when one renderer writes through an alias",
      code: 'import { useRender } from "@base-ui/react/use-render"; interface Input { title: string } function Tag(p: Input, k: keyof Input) { const alias = p; alias[k] = ""; return useRender({ props: p }); } function Label(p: Input) { return <span>{p.title}</span>; }',
      output: null,
      errors: [{ messageId: "mutableComponentProp" }],
    },
    {
      name: "fixes extra fields on a Base UI component without JSX",
      code: 'import { useRender } from "@base-ui/react/use-render"; function Tag({ active, ...props }: useRender.ComponentProps<"span"> & { active?: boolean }) { return useRender({ props }); }',
      output: 'import { useRender } from "@base-ui/react/use-render"; function Tag({ active, ...props }: useRender.ComponentProps<"span"> & { readonly active?: boolean }) { return useRender({ props }); }',
      errors: [{ messageId: "mutableComponentProp" }],
    },
    {
      name: "resolves an aliased hook and same-file props without JSX syntax",
      code: 'import { useRender as draw } from "@base-ui/react/use-render"; interface Input { title: string } const Tag = (p: Input) => draw({ props: p });',
      output: 'import { useRender as draw } from "@base-ui/react/use-render"; interface Input { readonly title: string } const Tag = (p: Input) => draw({ props: p });',
      errors: [{ messageId: "mutableComponentProp" }],
    },
    {
      name: "follows the returned local element but does not fix a written prop",
      code: 'import * as ui from "@base-ui/react/use-render"; export default function (p: { title: string }) { p.title = "new"; const tag = ui.useRender({ props: p }); return tag; }',
      output: null,
      errors: [{ messageId: "mutableComponentProp" }],
    },
    { name: 'fixes an interface and the type alias it is extended with together', code: 'export interface AProps { x: string } export type BProps = { x: string }; export interface CProps extends AProps, BProps { y: string }', output: 'export interface AProps { readonly x: string } export type BProps = { readonly x: string }; export interface CProps extends AProps, BProps { readonly y: string }', errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }] },
    { name: 'fixes props beside a list and a lookup of props filled by key', code: 'export interface RowProps { id: string } export function fill(rows: RowProps[], byId: Record<string, RowProps>, r: RowProps, i: number) { rows[i] = r; byId[r.id] = r; }', output: 'export interface RowProps { readonly id: string } export function fill(rows: RowProps[], byId: Record<string, RowProps>, r: RowProps, i: number) { rows[i] = r; byId[r.id] = r; }', errors: [{ messageId: "mutableComponentProp" }] },
    { name: 'fixes interfaces that share bases in a chain', code: 'export interface AProps { x: string } export interface EProps { x: string } interface Other { z: string } export interface CProps extends AProps, Other { c: string } export interface DProps extends AProps, EProps { d: string }', output: 'export interface AProps { readonly x: string } export interface EProps { readonly x: string } interface Other { z: string } export interface CProps extends AProps, Other { readonly c: string } export interface DProps extends AProps, EProps { readonly d: string }', errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }] },
    { name: "fixes inline props beside a computed write to another type of the file", code: 'interface Draft { a: string } export function set(d: Draft, k: keyof Draft) { d[k] = "z"; } export function Box(props: { n: string }) { return <div>{props.n}</div>; }', output: 'interface Draft { a: string } export function set(d: Draft, k: keyof Draft) { d[k] = "z"; } export function Box(props: { readonly n: string }) { return <div>{props.n}</div>; }', errors: [{ messageId: "mutableComponentProp" }] },
    { name: "leaves a props type alias alone that is written by a computed key", code: 'export type BoxProps = { n: string }; export function Box(props: BoxProps) { return <div>{props.n}</div>; } export function set(p: BoxProps, k: keyof BoxProps) { p[k] = "z"; }', output: null, errors: [{ messageId: "mutableComponentProp" }] },
    { name: "fixes props beside a computed write to another value", code: "export interface BoxProps { n: string } export function Box(props: BoxProps) { const counts: Record<string, number> = {}; counts[props.n] = 1; return <div>{props.n}</div>; }", output: "export interface BoxProps { readonly n: string } export function Box(props: BoxProps) { const counts: Record<string, number> = {}; counts[props.n] = 1; return <div>{props.n}</div>; }", errors: [{ messageId: "mutableComponentProp" }] },
    { name: "fixes two extended interfaces together", code: "export interface AProps { id: string } export interface BProps { id: string } export interface CProps extends AProps, BProps {} export function C(p: CProps) { return <i>{p.id}</i>; }", output: "export interface AProps { readonly id: string } export interface BProps { readonly id: string } export interface CProps extends AProps, BProps {} export function C(p: CProps) { return <i>{p.id}</i>; }", errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }] },
    { name: "leaves code alone that the edit would stop from compiling: dynKey", code: "export interface BoxProps { n: string; m: string } export function Box(props: BoxProps) { const c: BoxProps = { ...props }; for (const k of [\"n\", \"m\"] as const) { c[k] = \"z\"; } return <div>{c.n}</div>; }", output: null, errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }] },
    { name: "leaves code alone that the edit would stop from compiling: dynKeyof", code: "export interface BoxProps { n: string; m: string } export function set(p: BoxProps, k: keyof BoxProps, v: string) { p[k] = v; } export function Box(props: BoxProps) { return <div>{props.n}</div>; }", output: null, errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }] },
    { name: "leaves code alone that the edit would stop from compiling: computedMember", code: "export interface CfgProps { a?: string; b?: string } export function A(p: CfgProps) { const o: CfgProps = {}; (Object.keys(p) as (keyof CfgProps)[]).forEach((key) => { o[key] = p[key]; }); return <i>{o.a}</i>; }", output: null, errors: [{ messageId: "mutableComponentProp" }, { messageId: "mutableComponentProp" }] },
    { name: "leaves code alone that the edit would stop from compiling: typedNew", code: "export interface NodeProps { x: number } class N { props: NodeProps = { x: 1 }; } export function A(p: NodeProps) { const n = new N(); n.props.x = 2; return <i>{p.x}</i>; }", output: null, errors: [{ messageId: "mutableComponentProp" }] },
    { name: "leaves code alone that the edit would stop from compiling: cloned", code: "export interface BoxProps { n: number } export function Box(props: BoxProps) { const d = structuredClone(props); d.n = 1; return <div>{d.n}</div>; }", output: null, errors: [{ messageId: "mutableComponentProp" }], filename: "src/view.tsx" },
    { name: "leaves code alone that the edit would stop from compiling: quoted", code: "export interface BoxProps { \"aria-label\"?: string } export function Box(props: BoxProps) { props[\"aria-label\"] = \"x\"; return <div>{props[\"aria-label\"]}</div>; }", output: null, errors: [{ messageId: "mutableComponentProp" }], filename: "src/view.tsx" },
    { name: "leaves code alone that the edit would stop from compiling: writeProp", code: "export interface BoxProps { n: number } export function Box(props: BoxProps) { props.n = 2; return <div>{props.n}</div>; }", output: null, errors: [{ messageId: "mutableComponentProp" }] },
    { name: "leaves code alone that the edit would stop from compiling: del", code: "export interface BoxProps { n?: number } export function Box(props: BoxProps) { delete props.n; props[\"n\"] = 1; return <div>{props.n}</div>; }", output: null, errors: [{ messageId: "mutableComponentProp" }] },
    { name: "leaves code alone that the edit would stop from compiling: pick", code: "export interface BoxProps { n: number } export function Box(props: BoxProps) { const s: Pick<BoxProps, \"n\"> = { n: 1 }; s.n++; return <div>{props.n}{s.n}</div>; }", output: null, errors: [{ messageId: "mutableComponentProp" }] },
    { name: "leaves code alone that the edit would stop from compiling: destructWrite", code: "export interface BoxProps { n: number } export function Box(props: BoxProps) { [props.n] = [1]; ({ a: props.n } = { a: 2 }); return <div>{props.n}</div>; }", output: null, errors: [{ messageId: "mutableComponentProp" }] },
    {
      name: "reports and autofixes mutable exported *Props interface",
      code: "export interface ButtonProps { label: string; readonly count: number; }",
      output: "export interface ButtonProps { readonly label: string; readonly count: number; }",
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" } }],
    },
    {
      name: "reports and autofixes mutable exported *Props type literal",
      code: "export type ButtonProps = { label: string; disabled?: boolean };",
      output: "export type ButtonProps = { readonly label: string; readonly disabled?: boolean };",
      errors: [
        { messageId: "mutableComponentProp", data: { name: "label" } },
        { messageId: "mutableComponentProp", data: { name: "disabled" } },
      ],
    },
    {
      name: "uses explicit modifiers in an exported multiline props alias",
      code: [
        "export type ButtonProps = {",
        "  label: string;",
        "  onClick?: () => void;",
        "  readonly details: { value: string };",
        "};",
      ].join("\n"),
      output: [
        "export type ButtonProps = {",
        "  readonly label: string;",
        "  readonly onClick?: () => void;",
        "  readonly details: { value: string };",
        "};",
      ].join("\n"),
      errors: [
        { messageId: "mutableComponentProp", data: { name: "label" } },
        { messageId: "mutableComponentProp", data: { name: "onClick" } },
      ],
    },
    {
      name: "suggests wrapping a private JSX component's entire multiline literal",
      code: buttonSource("{\n  label: string;\n  onClick?: () => void;\n}"),
      output: buttonSource("{\n  readonly label: string;\n  readonly onClick?: () => void;\n}"),
      errors: [
        {
          messageId: "mutableComponentProp",
          data: { name: "label" },
          suggestions: [{
            messageId: "wrapProps",
            output: buttonSource("Readonly<{\n  label: string;\n  onClick?: () => void;\n}>"),
          }],
        },
        { messageId: "mutableComponentProp", data: { name: "onClick" }, suggestions: [] },
      ],
    },
    {
      name: "keeps the property fix for part of an intersection props type",
      code: buttonSource("Options & {\n  label: string;\n}"),
      output: buttonSource("Options & {\n  readonly label: string;\n}"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "keeps the property fix when JSX infers the component's type parameters",
      code: buttonSource("{\n  label: Value;\n}", "", "<Value>"),
      output: buttonSource("{\n  readonly label: Value;\n}", "", "<Value>"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "keeps the property fix when a rest binding retains the props object",
      code: 'function Button({ ...props }: {\n  label: string;\n}) { return <div>{props.label}</div>; }\nexport const view = <Button label="ok" />;',
      output: 'function Button({ ...props }: {\n  readonly label: string;\n}) { return <div>{props.label}</div>; }\nexport const view = <Button label="ok" />;',
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "keeps the property fix when the component body can name the whole props type",
      code: 'function Button(props: {\n  label: string;\n}) { const copy: typeof props = props; return <div>{copy.label}</div>; }\nexport const view = <Button label="ok" />;',
      output: 'function Button(props: {\n  readonly label: string;\n}) { const copy: typeof props = props; return <div>{copy.label}</div>; }\nexport const view = <Button label="ok" />;',
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "keeps the property fix when a parameter initializer infers the whole props type",
      options: [{ fixStyle: "private-wrapper" }],
      code: componentWithContextualDefault("{\n  label: string;\n}"),
      output: componentWithContextualDefault("{\n  readonly label: string;\n}"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "uses explicit modifiers when a private component supplies an exported type",
      code: buttonSource("{\n  label: string;\n}") + "\nexport type PublicInput = Parameters<typeof Button>[0];",
      output: buttonSource("{\n  readonly label: string;\n}") + "\nexport type PublicInput = Parameters<typeof Button>[0];",
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "keeps the property fix when a JSX spread contextualizes the whole props type",
      options: [{ fixStyle: "private-wrapper" }],
      code: buttonSource("{\n  label: string;\n}") + '\nexport const spread = <Button {...{ label: "ok" }} />;',
      output: buttonSource("{\n  readonly label: string;\n}") + '\nexport const spread = <Button {...{ label: "ok" }} />;',
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "keeps the property fix when JSX can contextualize a public generator input",
      options: [{ fixStyle: "private-wrapper" }],
      code: managedJsxGenerator("{\n  label: string;\n}"),
      output: managedJsxGenerator("{\n  readonly label: string;\n}"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "preserves inference when props already contain a readonly modifier",
      options: [{ fixStyle: "private-wrapper" }],
      code: managedJsxWithUnwrap("{\n  readonly label: string;\n  count: number;\n}"),
      output: managedJsxWithUnwrap("{\n  readonly label: string;\n  readonly count: number;\n}"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "count" }, suggestions: [] }],
    },
    {
      name: "preserves conditional inference in a custom global JSX attribute mapping",
      options: [{ fixStyle: "private-wrapper" }],
      code: managedJsxWithConditional("{\n  label: string;\n}"),
      output: managedJsxWithConditional("{\n  readonly label: string;\n}"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "allows wrapping when the JSX attribute mapping returns the original props type",
      options: [{ fixStyle: "private-wrapper" }],
      code: buttonSource("{\n  label: string;\n}", "declare global { namespace JSX { type LibraryManagedAttributes<C, P> = P; } }\n"),
      output: null,
      errors: [{
        messageId: "mutableComponentProp",
        data: { name: "label" },
        suggestions: [{
          messageId: "wrapProps",
          output: buttonSource("Readonly<{\n  label: string;\n}>", "declare global { namespace JSX { type LibraryManagedAttributes<C, P> = P; } }\n"),
        }],
      }],
    },
    {
      name: "keeps property modifiers when intrinsic attributes contextually expose the props",
      options: [{ fixStyle: "private-wrapper" }],
      code: jsxWithPolymorphicIntrinsicAttributes("{\n  label: string;\n}"),
      output: jsxWithPolymorphicIntrinsicAttributes("{\n  readonly label: string;\n}"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "preserves conditional inference in a custom React JSX attribute mapping",
      options: [{ fixStyle: "private-wrapper" }],
      code: managedJsxWithConditional("{\n  label: string;\n}", "react"),
      output: managedJsxWithConditional("{\n  readonly label: string;\n}", "react"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "preserves React JSX inference when a local value shares the namespace name",
      options: [{ fixStyle: "private-wrapper" }],
      code: managedJsxWithConditional("{\n  label: string;\n}", "shadowed-react"),
      output: managedJsxWithConditional("{\n  readonly label: string;\n}", "shadowed-react"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "keeps the property fix when a JSX pragma can select different attributes",
      options: [{ fixStyle: "private-wrapper" }],
      code: buttonSource("{\n  label: string;\n}", "/** @jsxImportSource custom-runtime */\n"),
      output: buttonSource("{\n  readonly label: string;\n}", "/** @jsxImportSource custom-runtime */\n"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "offers only the whole-literal suggestion when the private-wrapper style is selected",
      options: [{ fixStyle: "private-wrapper" }],
      code: buttonSource("{\n  label: string;\n  onClick?: () => void;\n}"),
      output: null,
      errors: [
        {
          messageId: "mutableComponentProp",
          data: { name: "label" },
          suggestions: [{
            messageId: "wrapProps",
            output: buttonSource("Readonly<{\n  label: string;\n  onClick?: () => void;\n}>"),
          }],
        },
        { messageId: "mutableComponentProp", data: { name: "onClick" }, suggestions: [] },
      ],
    },
    {
      name: "uses explicit modifiers when a component is exported by name",
      code: buttonSource("{\n  label: string;\n}") + "\nexport { Button };",
      output: buttonSource("{\n  readonly label: string;\n}") + "\nexport { Button };",
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "uses property modifiers when the utility name is shadowed by a type parameter",
      code: buttonSource("{\n  label: Readonly;\n}", "", "<Readonly>"),
      output: buttonSource("{\n  readonly label: Readonly;\n}", "", "<Readonly>"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "uses property modifiers when the utility name is a local alias",
      code: buttonSource("{\n  label: string;\n}", "type Readonly<T> = T;\n"),
      output: buttonSource("{\n  readonly label: string;\n}", "type Readonly<T> = T;\n"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "uses property modifiers when type information is disabled",
      settings: { sarj: { typeAware: false } },
      code: buttonSource("{\n  label: string;\n}"),
      output: buttonSource("{\n  readonly label: string;\n}"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "uses property modifiers when the standard utility is unavailable",
      filename: "src/no-default-lib.tsx",
      code: buttonSource("{\n  label: string;\n}", '/// <reference no-default-lib="true" />\n'),
      output: buttonSource("{\n  readonly label: string;\n}", '/// <reference no-default-lib="true" />\n'),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "fixes only named properties in a literal with a computed property",
      code: buttonSource("{\n  label: string;\n  [KEY]: boolean;\n}", 'const KEY = "extra";\n'),
      output: buttonSource("{\n  readonly label: string;\n  [KEY]: boolean;\n}", 'const KEY = "extra";\n'),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "keeps per-property fixes where comments may scope a lint directive",
      code: buttonSource("{\n  // Internal label.\n  label: string;\n}"),
      output: buttonSource("{\n  // Internal label.\n  readonly label: string;\n}"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "keeps per-property fixes when a lint directive precedes the literal",
      code: buttonSource("/* eslint-disable-next-line other/rule */ {\n  label: string;\n}"),
      output: buttonSource("/* eslint-disable-next-line other/rule */ {\n  readonly label: string;\n}"),
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] }],
    },
    {
      name: "supplies the explicit modifier required by a unique symbol property",
      code: buttonSource("{\n  id: unique symbol;\n  label: string;\n}"),
      output: buttonSource("{\n  readonly id: unique symbol;\n  readonly label: string;\n}"),
      errors: [
        { messageId: "mutableComponentProp", data: { name: "id" }, suggestions: [] },
        { messageId: "mutableComponentProp", data: { name: "label" }, suggestions: [] },
      ],
    },
    {
      name: "reports and autofixes non-*Props interface used by JSX component",
      filename: "src/card.tsx",
      code: "interface CardInput { title: string; } export function Card({ title }: CardInput) { return <div>{title}</div>; }",
      output: "interface CardInput { readonly title: string; } export function Card({ title }: CardInput) { return <div>{title}</div>; }",
      errors: [{ messageId: "mutableComponentProp", data: { name: "title" } }],
    },
    {
      name: "reports and autofixes inline props type literal on JSX arrow component",
      filename: "src/badge.tsx",
      code: "export const Badge = ({ text }: { text: string }) => <span>{text}</span>;",
      output: "export const Badge = ({ text }: { readonly text: string }) => <span>{text}</span>;",
      errors: [{ messageId: "mutableComponentProp", data: { name: "text" } }],
    },
    {
      name: "reports and autofixes inline intersection and same-file referenced interface",
      filename: "src/editor.tsx",
      code: [
        "interface EditorProps { language: string; }",
        'export function Editor({ language, extra }: EditorProps & React.ComponentProps<"div"> & { extra?: boolean }) {',
        "  return <div>{language}{String(extra)}</div>;",
        "}",
      ].join("\n"),
      output: [
        "interface EditorProps { readonly language: string; }",
        'export function Editor({ language, extra }: EditorProps & React.ComponentProps<"div"> & { readonly extra?: boolean }) {',
        "  return <div>{language}{String(extra)}</div>;",
        "}",
      ].join("\n"),
      errors: [
        { messageId: "mutableComponentProp", data: { name: "language" } },
        { messageId: "mutableComponentProp", data: { name: "extra" } },
      ],
    },
    {
      name: "reports and autofixes only non-Readonly branch in mixed intersection",
      filename: "src/mixed.tsx",
      code: "export type MixedProps = Readonly<{ a: string }> & { b: number };",
      output: "export type MixedProps = Readonly<{ a: string }> & { readonly b: number };",
      errors: [{ messageId: "mutableComponentProp", data: { name: "b" } }],
    },
    {
      name: "reports and autofixes discriminated union Props type alias",
      filename: "src/notice.tsx",
      code: 'export type NoticeProps = { email: string; kind: "named" } | { kind: "anon" };',
      output: 'export type NoticeProps = { readonly email: string; readonly kind: "named" } | { readonly kind: "anon" };',
      errors: [
        { messageId: "mutableComponentProp", data: { name: "email" } },
        { messageId: "mutableComponentProp", data: { name: "kind" } },
        { messageId: "mutableComponentProp", data: { name: "kind" } },
      ],
    },
    {
      name: "reports and autofixes React.FC with referenced interface and inline literal",
      filename: "src/fc.tsx",
      code: [
        "interface AlertProps { message: string; }",
        "export const Alert: React.FC<AlertProps> = ({ message }) => <div>{message}</div>;",
        "export const Clock: React.FC<{ date: string }> = ({ date }) => <time>{date}</time>;",
      ].join("\n"),
      output: [
        "interface AlertProps { readonly message: string; }",
        "export const Alert: React.FC<AlertProps> = ({ message }) => <div>{message}</div>;",
        "export const Clock: React.FC<{ readonly date: string }> = ({ date }) => <time>{date}</time>;",
      ].join("\n"),
      errors: [
        { messageId: "mutableComponentProp", data: { name: "message" } },
        { messageId: "mutableComponentProp", data: { name: "date" } },
      ],
    },
    {
      name: "reports and autofixes forwardRef, memo, memo(forwardRef), and export default memo",
      filename: "src/wrapped.tsx",
      code: [
        "interface ButtonProps { label: string; }",
        "interface RowProps { checked: boolean; }",
        "interface ItemProps { count: number; }",
        "export const ActionButton = React.forwardRef<HTMLButtonElement, ButtonProps>(({ label }, ref) => <button ref={ref}>{label}</button>);",
        "export const Row = memo(function Row({ checked }: RowProps) { return <div>{String(checked)}</div>; });",
        "export const Item = memo(forwardRef<HTMLDivElement, ItemProps>(({ count }, ref) => <div ref={ref}>{count}</div>));",
        "export default memo(({ title }: { title: string }) => <h1>{title}</h1>);",
      ].join("\n"),
      output: [
        "interface ButtonProps { readonly label: string; }",
        "interface RowProps { readonly checked: boolean; }",
        "interface ItemProps { readonly count: number; }",
        "export const ActionButton = React.forwardRef<HTMLButtonElement, ButtonProps>(({ label }, ref) => <button ref={ref}>{label}</button>);",
        "export const Row = memo(function Row({ checked }: RowProps) { return <div>{String(checked)}</div>; });",
        "export const Item = memo(forwardRef<HTMLDivElement, ItemProps>(({ count }, ref) => <div ref={ref}>{count}</div>));",
        "export default memo(({ title }: { readonly title: string }) => <h1>{title}</h1>);",
      ].join("\n"),
      errors: [
        { messageId: "mutableComponentProp", data: { name: "label" } },
        { messageId: "mutableComponentProp", data: { name: "checked" } },
        { messageId: "mutableComponentProp", data: { name: "count" } },
        { messageId: "mutableComponentProp", data: { name: "title" } },
      ],
    },
    {
      name: "reports and autofixes PropsWithChildren inline props",
      filename: "src/layout.tsx",
      code: "export function Layout({ title, children }: PropsWithChildren<{ title: string }>) { return <section><h1>{title}</h1>{children}</section>; }",
      output: "export function Layout({ title, children }: PropsWithChildren<{ readonly title: string }>) { return <section><h1>{title}</h1>{children}</section>; }",
      errors: [{ messageId: "mutableComponentProp", data: { name: "title" } }],
    },
    {
      name: "reports and autofixes anonymous default-exported JSX function component",
      filename: "src/default-fn.tsx",
      code: "export default function ({ title }: { title: string }) { return <div>{title}</div>; }",
      output: "export default function ({ title }: { readonly title: string }) { return <div>{title}</div>; }",
      errors: [{ messageId: "mutableComponentProp", data: { name: "title" } }],
    },
    {
      name: "reports and autofixes separate named and aliased Props type exports",
      filename: "src/exports.ts",
      code: [
        "interface ButtonProps { label: string; }",
        "interface Internal { size: number; }",
        "export type { ButtonProps };",
        "export type { Internal as SizeProps };",
      ].join("\n"),
      output: [
        "interface ButtonProps { readonly label: string; }",
        "interface Internal { readonly size: number; }",
        "export type { ButtonProps };",
        "export type { Internal as SizeProps };",
      ].join("\n"),
      errors: [
        { messageId: "mutableComponentProp", data: { name: "label" } },
        { messageId: "mutableComponentProp", data: { name: "size" } },
      ],
    },
    {
      name: "reports and autofixes declaration-merged exported Props interfaces",
      filename: "src/merged.ts",
      code: [
        "export interface ButtonProps { label: string; }",
        "export interface ButtonProps { disabled?: boolean; }",
      ].join("\n"),
      output: [
        "export interface ButtonProps { readonly label: string; }",
        "export interface ButtonProps { readonly disabled?: boolean; }",
      ].join("\n"),
      errors: [
        { messageId: "mutableComponentProp", data: { name: "label" } },
        { messageId: "mutableComponentProp", data: { name: "disabled" } },
      ],
    },
    {
      name: "reports and autofixes string-literal property keys",
      filename: "src/aria.tsx",
      code: 'export interface IconProps { "aria-label": string; }',
      output: 'export interface IconProps { readonly "aria-label": string; }',
      errors: [{ messageId: "mutableComponentProp", data: { name: '"aria-label"' } }],
    },
    {
      name: "reports and autofixes component returning JSX only inside callback",
      filename: "src/list.tsx",
      code: "export function Names({ items }: { items: string[] }) { return items.map((x) => <span key={x}>{x}</span>); }",
      output: "export function Names({ items }: { readonly items: string[] }) { return items.map((x) => <span key={x}>{x}</span>); }",
      errors: [{ messageId: "mutableComponentProp", data: { name: "items" } }],
    },
    {
      name: "reports and autofixes computed React['memo'] / React['forwardRef'], assertion-wrapped defaults, and VFC/SFC",
      filename: "src/computed-and-wrapped.tsx",
      code: [
        "interface BannerProps { text: string; }",
        "interface LegacyProps { label: string; }",
        'export const Banner = React["memo"](function Banner({ text }: BannerProps) { return <div>{text}</div>; });',
        "export const Legacy: React.VFC<LegacyProps> = ({ label }) => <span>{label}</span>;",
        "export default (({ count }: { count: number }) => <b>{count}</b>) satisfies React.ComponentType<{ count: number }>;",
      ].join("\n"),
      output: [
        "interface BannerProps { readonly text: string; }",
        "interface LegacyProps { readonly label: string; }",
        'export const Banner = React["memo"](function Banner({ text }: BannerProps) { return <div>{text}</div>; });',
        "export const Legacy: React.VFC<LegacyProps> = ({ label }) => <span>{label}</span>;",
        "export default (({ count }: { readonly count: number }) => <b>{count}</b>) satisfies React.ComponentType<{ count: number }>;",
      ].join("\n"),
      errors: [
        { messageId: "mutableComponentProp", data: { name: "text" } },
        { messageId: "mutableComponentProp", data: { name: "label" } },
        { messageId: "mutableComponentProp", data: { name: "count" } },
      ],
    },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-readonly-component-props"])).resolves.toBeGreaterThan(0);
});
