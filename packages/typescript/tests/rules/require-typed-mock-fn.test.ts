import rule from "../../src/rules/require-typed-mock-fn.js";
import { ruleTester } from "./_tester.js";

const FILE = "store.test.ts";
const VITEST = "import { vi } from 'vitest'; ";
const ERRORS = [{ messageId: "mockSignature" }];

ruleTester().run("require-typed-mock-fn", rule, {
  valid: [
    { name: "typed contract", filename: FILE, code: VITEST + "const save = vi.fn<Store['save']>();" },
    { name: "binding type context", filename: FILE, code: VITEST + "const save: Mock<Store['save']> = vi.fn();" },
    { name: "infers implementation signature", filename: FILE, code: VITEST + "const save = vi.fn((id: string) => ({ id }));" },
    { name: "inline typed callback", filename: FILE, code: VITEST + "listen(vi.fn());" },
    { name: "checked module factory", filename: FILE, code: VITEST + "vi.mock('http', () => ({ get: vi.fn() }) satisfies Http);" },
    { name: "shadowed binding", filename: FILE, code: VITEST + "function run(vi: Local) { return vi.fn().mockReturnValue(1); }" },
  ],
  invalid: [
    { name: "untyped stored mock", filename: FILE, code: VITEST + "const save = vi.fn();", errors: ERRORS },
    { name: "configured through aliased framework", filename: FILE, code: "import { vi as mocks } from 'vitest'; use(mocks.fn().mockResolvedValueOnce({ ok: 1 }));", errors: ERRORS },
    { name: "mock factory property", filename: FILE, code: VITEST + "vi.mock('http', () => ({ get: vi.fn() }));", errors: ERRORS },
    { name: "hoisted mock property", filename: FILE, code: VITEST + "const { save } = vi.hoisted(() => ({ save: vi.fn() }));", errors: ERRORS },
  ],
});

const SUGGESTION = (output: string) => [{ messageId: "mockSignature", suggestions: [{ messageId: "typeFromModule", output: VITEST + output }] }];

ruleTester().run("require-typed-mock-fn suggestions", rule, {
  valid: [],
  invalid: [
    {
      name: "factory property",
      filename: FILE,
      code: VITEST + "vi.mock('./http', () => ({ get: vi.fn() }));",
      errors: SUGGESTION("vi.mock('./http', () => ({ get: vi.fn<typeof import(\"./http\").get>() }));"),
    },
    {
      name: "configured factory property in a block factory",
      filename: FILE,
      code: VITEST + "vi.mock('./http', async () => { return { get: vi.fn().mockResolvedValue(1) }; });",
      errors: SUGGESTION("vi.mock('./http', async () => { return { get: vi.fn<typeof import(\"./http\").get>().mockResolvedValue(1) }; });"),
    },
    {
      name: "stored mock wired into a factory",
      filename: FILE,
      code: VITEST + "const get = vi.fn(); vi.mock('./http', () => ({ fetchUser: get }));",
      errors: SUGGESTION("const get = vi.fn<typeof import(\"./http\").fetchUser>(); vi.mock('./http', () => ({ fetchUser: get }));"),
    },
    {
      name: "destructured hoisted mock",
      filename: FILE,
      code: VITEST + "const { get } = vi.hoisted(() => ({ get: vi.fn() })); vi.mock('./http', () => ({ get }));",
      errors: SUGGESTION("const { get } = vi.hoisted(() => ({ get: vi.fn<typeof import(\"./http\").get>() })); vi.mock('./http', () => ({ get }));"),
    },
    {
      name: "hoisted mock object member",
      filename: FILE,
      code: VITEST + "const mocks = vi.hoisted(() => { return { get: vi.fn() }; }); vi.mock('./http', () => ({ load: mocks.get }));",
      errors: SUGGESTION("const mocks = vi.hoisted(() => { return { get: vi.fn<typeof import(\"./http\").load>() }; }); vi.mock('./http', () => ({ load: mocks.get }));"),
    },
    {
      name: "nested factory member",
      filename: FILE,
      code: VITEST + "vi.mock('./services', () => ({ Services: { forRequest: vi.fn() } }));",
      errors: SUGGESTION("vi.mock('./services', () => ({ Services: { forRequest: vi.fn<typeof import(\"./services\").Services.forRequest>() } }));"),
    },
    {
      name: "member of a returned object",
      filename: FILE,
      code: VITEST + "const { refresh } = vi.hoisted(() => ({ refresh: vi.fn() })); vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh }) }));",
      errors: SUGGESTION("const { refresh } = vi.hoisted(() => ({ refresh: vi.fn<ReturnType<typeof import(\"next/navigation\").useRouter>[\"refresh\"]>() })); vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh }) }));"),
    },
    {
      name: "member of a resolved object",
      filename: FILE,
      code: VITEST + "const list = vi.fn(); vi.mock('./services', () => ({ Services: { forRequest: () => Promise.resolve({ organization: { list } }) } }));",
      errors: SUGGESTION("const list = vi.fn<Awaited<ReturnType<typeof import(\"./services\").Services.forRequest>>[\"organization\"][\"list\"]>(); vi.mock('./services', () => ({ Services: { forRequest: () => Promise.resolve({ organization: { list } }) } }));"),
    },
    {
      name: "async factory member",
      filename: FILE,
      code: VITEST + "const { run } = vi.hoisted(() => ({ run: vi.fn() })); vi.mock('./jobs', () => ({ start: async () => ({ run }) }));",
      errors: SUGGESTION("const { run } = vi.hoisted(() => ({ run: vi.fn<Awaited<ReturnType<typeof import(\"./jobs\").start>>[\"run\"]>() })); vi.mock('./jobs', () => ({ start: async () => ({ run }) }));"),
    },
    {
      name: "renamed hoisted binding",
      filename: FILE,
      code: VITEST + "const { get: load } = vi.hoisted(() => ({ get: vi.fn() })); vi.mock('./http', () => ({ fetch: load }));",
      errors: SUGGESTION("const { get: load } = vi.hoisted(() => ({ get: vi.fn<typeof import(\"./http\").fetch>() })); vi.mock('./http', () => ({ fetch: load }));"),
    },
    {
      name: "configured stored mock",
      filename: FILE,
      code: VITEST + "const get = vi.fn().mockReturnValue(1); vi.mock('./http', () => ({ get }));",
      errors: SUGGESTION("const get = vi.fn<typeof import(\"./http\").get>().mockReturnValue(1); vi.mock('./http', () => ({ get }));"),
    },
    {
      name: "no suggestion for a nested binding that shadows a factory reference",
      filename: FILE,
      code: VITEST + "vi.mock('./http', () => ({ get })); it('x', () => { const get = vi.fn(); });",
      errors: [{ messageId: "mockSignature", suggestions: [] }],
    },
    {
      name: "no suggestion when a mock replaces two members",
      filename: FILE,
      code: VITEST + "const get = vi.fn(); vi.mock('./a', () => ({ get })); vi.mock('./b', () => ({ get }));",
      errors: [{ messageId: "mockSignature", suggestions: [] }],
    },
    {
      name: "no suggestion without a module factory",
      filename: FILE,
      code: VITEST + "const save = vi.fn();",
      errors: [{ messageId: "mockSignature", suggestions: [] }],
    },
  ],
});

const CONTEXT = (output: string) => [{ messageId: "mockSignature", suggestions: [{ messageId: "typeFromContext", output: VITEST + output }] }];
const NO_SUGGESTION = [{ messageId: "mockSignature", suggestions: [] }];

ruleTester().run("require-typed-mock-fn contextual suggestions", rule, {
  valid: [
    { filename: FILE, code: VITEST + "import { run } from './runner'; const save = vi.fn<NonNullable<NonNullable<Parameters<typeof run>[0]>[\"save\"]>>(); run({ save });" },
  ],
  invalid: [
    {
      name: "stored mock passed to imported function",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; const save = vi.fn(); run(save);",
      errors: CONTEXT("import { run } from './runner'; const save = vi.fn<NonNullable<Parameters<typeof run>[0]>>(); run(save);"),
    },
    {
      name: "configured mock in a callable's object argument",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; const save = vi.fn().mockResolvedValue(true); run(1, { onSave: save });",
      errors: CONTEXT("import { run } from './runner'; const save = vi.fn<NonNullable<NonNullable<Parameters<typeof run>[1]>[\"onSave\"]>>().mockResolvedValue(true); run(1, { onSave: save });"),
    },
    {
      name: "direct imported argument may select an overload invisible to the rule",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; run('data', vi.fn().mockReturnValue(true));",
      errors: NO_SUGGESTION,
    },
    {
      name: "direct configured argument has no stored collaborator binding",
      filename: FILE,
      code: VITEST + "function run(save: () => boolean) { return save(); } run(vi.fn().mockReturnValue(true));",
      errors: NO_SUGGESTION,
    },
    {
      name: "inferred const arrow has no explicit collaborator contract",
      filename: FILE,
      code: VITEST + "const run = (save) => save(); run(vi.fn().mockReturnValue(true));",
      errors: NO_SUGGESTION,
    },
    {
      name: "overloaded constant callable does not establish the selected signature",
      filename: FILE,
      code: VITEST + "const run: { (event: 'data', cb: (id: number) => boolean): void; (event: 'end', cb: () => boolean): void; } = (event: string, cb: (id: number) => boolean) => { if (event === 'data') cb(42); }; const listener = vi.fn().mockReturnValue(true); run('data', listener);",
      errors: NO_SUGGESTION,
    },
    {
      name: "global fetch replacement",
      filename: FILE,
      code: VITEST + "const fetcher = vi.fn(); vi.stubGlobal('fetch', fetcher);",
      errors: CONTEXT("const fetcher = vi.fn<NonNullable<typeof globalThis.fetch>>(); vi.stubGlobal('fetch', fetcher);"),
    },
    {
      name: "direct configured fetch replacement",
      filename: FILE,
      code: VITEST + "vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));",
      errors: CONTEXT("vi.stubGlobal('fetch', vi.fn<NonNullable<typeof globalThis.fetch>>().mockResolvedValue(response));"),
    },
    {
      name: "direct global object member replacement",
      filename: FILE,
      code: VITEST + "vi.stubGlobal('sessionStorage', { getItem: vi.fn().mockReturnValue(null) });",
      errors: CONTEXT("vi.stubGlobal('sessionStorage', { getItem: vi.fn<NonNullable<typeof globalThis.sessionStorage.getItem>>().mockReturnValue(null) });"),
    },
    {
      name: "stored replacement of a global object member",
      filename: FILE,
      code: VITEST + "const remove = vi.fn(); vi.stubGlobal('sessionStorage', { removeItem: remove });",
      errors: CONTEXT("const remove = vi.fn<NonNullable<typeof globalThis.sessionStorage.removeItem>>(); vi.stubGlobal('sessionStorage', { removeItem: remove });"),
    },
    {
      name: "nested window member replacement",
      filename: FILE,
      code: VITEST + "const push = vi.fn(); vi.stubGlobal('window', { history: { pushState: push } });",
      errors: CONTEXT("const push = vi.fn<NonNullable<typeof globalThis.window.history.pushState>>(); vi.stubGlobal('window', { history: { pushState: push } });"),
    },
    {
      name: "overridden global member",
      filename: FILE,
      code: VITEST + "vi.stubGlobal('sessionStorage', { getItem: vi.fn().mockReturnValue(null), ...other });",
      errors: NO_SUGGESTION,
    },
    {
      name: "unknown global method does not establish a callable contract",
      filename: FILE,
      code: VITEST + "vi.stubGlobal('window', { unknown: vi.fn().mockReturnValue(null) });",
      errors: NO_SUGGESTION,
    },
    {
      name: "dotted global object key cannot stand for a member path",
      filename: FILE,
      code: VITEST + "vi.stubGlobal('window', { 'history.pushState': vi.fn().mockReturnValue(null) });",
      errors: NO_SUGGESTION,
    },
    {
      name: "global name with a dot is not a global member",
      filename: FILE,
      code: VITEST + "vi.stubGlobal('window.history', { pushState: vi.fn().mockReturnValue(null) });",
      errors: NO_SUGGESTION,
    },
    {
      name: "non-Vitest global replacement",
      filename: FILE,
      code: VITEST + "const fetcher = vi.fn(); other.stubGlobal('fetch', fetcher);",
      errors: NO_SUGGESTION,
    },
    {
      name: "shadowed globalThis prevents fetch suggestion",
      filename: FILE,
      code: VITEST + "function install(globalThis: Local) { vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response)); }",
      errors: NO_SUGGESTION,
    },
    {
      name: "arbitrary global name has no established callable contract",
      filename: FILE,
      code: VITEST + "vi.stubGlobal('other', vi.fn().mockResolvedValue(response));",
      errors: NO_SUGGESTION,
    },
    {
      name: "direct configured mock nested in an object argument is ambiguous",
      filename: FILE,
      code: VITEST + "function run(id: number, deps: Deps) {} run(1, { service: { save: vi.fn().mockResolvedValue(true) } });",
      errors: NO_SUGGESTION,
    },
    {
      name: "stored mock nested in object argument is ambiguous",
      filename: FILE,
      code: VITEST + "function run(deps: Deps) {} const load = vi.fn(); run({ service: { load } });",
      errors: NO_SUGGESTION,
    },
    {
      name: "nested discriminated union argument cannot identify the selected callback",
      filename: FILE,
      code: VITEST + "function run(x: { kind: 'mixed'; service: { save(id: number | string): boolean } } | { kind: 'text'; service: { save(tag: string): boolean } }) {} const save = vi.fn(); save.mockImplementation((s: string) => s.startsWith('a')); run({ kind: 'mixed', service: { save } });",
      errors: NO_SUGGESTION,
    },
    {
      name: "direct configured component prop",
      filename: "store.test.tsx",
      code: VITEST + "interface Props { onSave(): Promise<boolean> } function Panel(props: Props) { return null; } const view = <Panel onSave={vi.fn().mockResolvedValue(true)} />;",
      errors: CONTEXT("interface Props { onSave(): Promise<boolean> } function Panel(props: Props) { return null; } const view = <Panel onSave={vi.fn<NonNullable<import(\"react\").ComponentProps<typeof Panel>[\"onSave\"]>>().mockResolvedValue(true)} />;"),
    },
    {
      name: "direct configured prop still reports without semantic services",
      filename: "store.test.tsx",
      settings: { sarj: { typeAware: false } },
      code: VITEST + "interface Props { onSave(): Promise<boolean> } function Panel(props: Props) { return null; } const view = <Panel onSave={vi.fn().mockResolvedValue(true)} />;",
      errors: NO_SUGGESTION,
    },
    {
      name: "direct imported component may have an invisible overload",
      filename: "store.test.tsx",
      code: VITEST + "import { Panel } from './panel'; const view = <Panel onSave={vi.fn().mockResolvedValue(true)} />;",
      errors: NO_SUGGESTION,
    },
    {
      name: "explicit discriminated union component props do not select a callback signature",
      filename: "store.test.tsx",
      code: VITEST + "function Panel(props: { kind: 'data'; onSave(id: number): boolean } | { kind: 'end'; onSave(): boolean }) { return <div />; } const view = <Panel kind='data' onSave={vi.fn().mockReturnValue(true)} />;",
      errors: NO_SUGGESTION,
    },
    {
      name: "a visible discriminated props alias remains ambiguous under Partial",
      filename: "store.test.tsx",
      code: VITEST + "type Props = { kind: 'data'; onSave(id: number): boolean } | { kind: 'end'; onSave(): boolean }; function Panel(props: Partial<Props>) { return <div />; } const view = <Panel kind='data' onSave={vi.fn().mockReturnValue(true)} />;",
      errors: NO_SUGGESTION,
    },
    {
      name: "indexed-access union props do not establish one callback contract",
      filename: "store.test.tsx",
      code: VITEST + "type Model = { props: { kind: 'mixed'; onSave(id: number | string): boolean } | { kind: 'text'; onSave(tag: string): boolean } }; function Panel(props: Model['props']) { return null; } const view = <Panel kind='mixed' onSave={vi.fn().mockImplementation((s: string) => s.startsWith('a'))} />;",
      errors: NO_SUGGESTION,
    },
    {
      name: "local generic callable has no established instantiation",
      filename: FILE,
      code: VITEST + "function run<T>(save: (value: T) => boolean) {} run(vi.fn().mockReturnValue(true));",
      errors: NO_SUGGESTION,
    },
    {
      name: "local overloaded function cannot identify the selected signature",
      filename: FILE,
      code: VITEST + "function run(event: 'data', cb: (id: number) => boolean): void; function run(event: 'end', cb: () => boolean): void; function run(event: string, cb: (id: number) => boolean) { if (event === 'data') cb(42); } run('data', vi.fn().mockReturnValue(true));",
      errors: NO_SUGGESTION,
    },
    {
      name: "nested object contract overridden by later spread",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; run({ service: { load: vi.fn().mockReturnValue(true) }, ...other });",
      errors: NO_SUGGESTION,
    },
    {
      name: "direct configured component prop overridden by later attribute",
      filename: "store.test.tsx",
      code: VITEST + "import { Panel } from './panel'; const view = <Panel onSave={vi.fn().mockResolvedValue(true)} {...other} />;",
      errors: NO_SUGGESTION,
    },
    {
      name: "direct configured argument with explicit type application",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; run<Other>(vi.fn().mockReturnValue(true));",
      errors: NO_SUGGESTION,
    },
    {
      name: "direct configured argument with asserted contract",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; run(vi.fn().mockReturnValue(true) as Other);",
      errors: NO_SUGGESTION,
    },
    {
      name: "prototype setter does not define an object property",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; run({ __proto__: vi.fn().mockReturnValue(true) });",
      errors: NO_SUGGESTION,
    },
    {
      name: "shadowed utility type prevents a direct suggestion",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; type NonNullable<T> = T; run(vi.fn().mockReturnValue(true));",
      errors: NO_SUGGESTION,
    },
    {
      name: "jsx prop of a local component",
      filename: "store.test.tsx",
      code: VITEST + "function Panel(props: Props) { return <div />; } const save = vi.fn(); const view = <Panel onSave={save} />;",
      errors: CONTEXT("function Panel(props: Props) { return <div />; } const save = vi.fn<NonNullable<import(\"react\").ComponentProps<typeof Panel>[\"onSave\"]>>(); const view = <Panel onSave={save} />;"),
    },
    {
      name: "jsx prop of imported component inside a test",
      filename: "store.test.tsx",
      code: VITEST + "import { Panel } from './panel'; it('x', () => { const save = vi.fn(); render(<Panel onSave={save} />); expect(save).toHaveBeenCalled(); });",
      errors: CONTEXT("import { Panel } from './panel'; it('x', () => { const save = vi.fn<NonNullable<import(\"react\").ComponentProps<typeof Panel>[\"onSave\"]>>(); render(<Panel onSave={save} />); expect(save).toHaveBeenCalled(); });"),
    },
    {
      name: "two distinct contextual contracts",
      filename: FILE,
      code: VITEST + "import { run, stop } from './runner'; const save = vi.fn(); run(save); stop(save);",
      errors: NO_SUGGESTION,
    },
    {
      name: "callable shadowed at annotation site",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; const save = vi.fn(); function f(run: Local) { run(save); }",
      errors: NO_SUGGESTION,
    },
    {
      name: "assertions do not supply collaborator contracts",
      filename: FILE,
      code: VITEST + "import { expect } from 'vitest'; const save = vi.fn(); expect(save).toHaveBeenCalled();",
      errors: NO_SUGGESTION,
    },
    {
      name: "spread arguments obscure parameter index",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; const save = vi.fn(); run(...args, save);",
      errors: NO_SUGGESTION,
    },
    {
      name: "asserted argument",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; const save = vi.fn(); run(save as Other);",
      errors: NO_SUGGESTION,
    },
    {
      name: "object property overridden by later spread",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; const save = vi.fn(); run({ save, ...other });",
      errors: NO_SUGGESTION,
    },
    {
      name: "jsx prop overridden by later spread",
      filename: "store.test.tsx",
      code: VITEST + "import { Panel } from './panel'; const save = vi.fn(); const view = <Panel onSave={save} {...other} />;",
      errors: NO_SUGGESTION,
    },
    {
      name: "JavaScript cannot receive a TypeScript generic",
      filename: "store.test.js",
      code: VITEST + "import { run } from './runner'; const save = vi.fn(); run(save);",
      errors: NO_SUGGESTION,
    },
    {
      name: "reassigned mock",
      filename: FILE,
      code: VITEST + "import { run } from './runner'; let save = vi.fn(); save = other; run(save);",
      errors: NO_SUGGESTION,
    },
  ],
});
