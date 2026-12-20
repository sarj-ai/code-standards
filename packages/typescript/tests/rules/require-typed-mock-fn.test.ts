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
