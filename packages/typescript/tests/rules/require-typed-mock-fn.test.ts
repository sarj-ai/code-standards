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

const SERVICE = 'Awaited<ReturnType<typeof import("./services").Services.forRequest>>';
const UNRESOLVED = { messageId: "mockSignature", suggestions: [] };

ruleTester().run("require-typed-mock-fn nested members", rule, {
  valid: [],
  invalid: [
    {
      name: "hoisted object wired into a factory",
      filename: FILE,
      code: VITEST + "const { settings } = vi.hoisted(() => ({ settings: { list: vi.fn() } })); vi.mock('./services', () => ({ Services: { forRequest: async () => ({ settings }) } }));",
      errors: SUGGESTION(`const { settings } = vi.hoisted(() => ({ settings: { list: vi.fn<${SERVICE}["settings"]["list"]>() } })); vi.mock('./services', () => ({ Services: { forRequest: async () => ({ settings }) } }));`),
    },
    {
      name: "hoisted object returned as the whole module",
      filename: FILE,
      code: VITEST + "const hooks = vi.hoisted(() => ({ analytics: { track: vi.fn() } })); vi.mock('./analytics', () => hooks.analytics);",
      errors: SUGGESTION("const hooks = vi.hoisted(() => ({ analytics: { track: vi.fn<typeof import(\"./analytics\").track>() } })); vi.mock('./analytics', () => hooks.analytics);"),
    },
    {
      name: "member assigned onto a callable mock",
      filename: FILE,
      code: VITEST + "const { toast } = vi.hoisted(() => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) })); vi.mock('sonner', () => ({ toast }));",
      errors: SUGGESTION("const { toast } = vi.hoisted(() => ({ toast: Object.assign(vi.fn(), { error: vi.fn<typeof import(\"sonner\").toast.error>() }) })); vi.mock('sonner', () => ({ toast }));"),
    },
    {
      name: "shadowed Object does not assign members",
      filename: FILE,
      code: VITEST + "import { Object } from './object'; const { toast } = vi.hoisted(() => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) })); vi.mock('sonner', () => ({ toast }));",
      errors: [UNRESOLVED],
    },
    {
      name: "member of a configured result",
      filename: FILE,
      code: VITEST + "const { forRequest, me } = vi.hoisted(() => ({ forRequest: vi.fn<Request>(), me: vi.fn() })); vi.mock('./services', () => ({ Services: { forRequest } })); beforeEach(() => { forRequest.mockResolvedValue({ user: { me } }); });",
      errors: SUGGESTION(`const { forRequest, me } = vi.hoisted(() => ({ forRequest: vi.fn<Request>(), me: vi.fn<${SERVICE}["user"]["me"]>() })); vi.mock('./services', () => ({ Services: { forRequest } })); beforeEach(() => { forRequest.mockResolvedValue({ user: { me } }); });`),
    },
    {
      name: "mock inside a configured result",
      filename: FILE,
      code: VITEST + "const mocks = vi.hoisted(() => ({ useRouter: vi.fn<Router>() })); vi.mock('next/navigation', () => ({ useRouter: mocks.useRouter })); it('x', () => { mocks.useRouter.mockReturnValueOnce({ push: vi.fn().mockReturnValue(1) }); });",
      errors: SUGGESTION("const mocks = vi.hoisted(() => ({ useRouter: vi.fn<Router>() })); vi.mock('next/navigation', () => ({ useRouter: mocks.useRouter })); it('x', () => { mocks.useRouter.mockReturnValueOnce({ push: vi.fn<ReturnType<typeof import(\"next/navigation\").useRouter>[\"push\"]>().mockReturnValue(1) }); });"),
    },
    {
      name: "result of a configured implementation through a local alias",
      filename: FILE,
      code: VITEST + "const mocks = vi.hoisted(() => ({ start: vi.fn<Start>() })); const { start } = mocks; vi.mock('./jobs', () => ({ start: mocks.start })); it('x', () => { const run = vi.fn(); start.mockImplementation(async () => ({ run })); });",
      errors: SUGGESTION("const mocks = vi.hoisted(() => ({ start: vi.fn<Start>() })); const { start } = mocks; vi.mock('./jobs', () => ({ start: mocks.start })); it('x', () => { const run = vi.fn<Awaited<ReturnType<typeof import(\"./jobs\").start>>[\"run\"]>(); start.mockImplementation(async () => ({ run })); });"),
    },
    {
      name: "rejected value is not a collaborator result",
      filename: FILE,
      code: VITEST + "const start = vi.fn<Start>(); const run = vi.fn(); vi.mock('./jobs', () => ({ start })); start.mockRejectedValue({ run });",
      errors: [UNRESOLVED],
    },
    {
      name: "shadowed configured mock has no module contract",
      filename: FILE,
      code: VITEST + "const start = vi.fn<Start>(); vi.mock('./jobs', () => ({ start })); function check(start: Local) { const run = vi.fn(); start.mockReturnValue({ run }); }",
      errors: [UNRESOLVED],
    },
    {
      name: "reassigned configured mock has no single contract",
      filename: FILE,
      code: VITEST + "let start = vi.fn<Start>(); vi.mock('./jobs', () => ({ start })); start = other; const run = vi.fn(); start.mockReturnValue({ run });",
      errors: [UNRESOLVED],
    },
    {
      name: "one mock used by two configured results",
      filename: FILE,
      code: VITEST + "const start = vi.fn<Start>(); const stop = vi.fn<Stop>(); const run = vi.fn(); vi.mock('./jobs', () => ({ start, stop })); start.mockReturnValue({ run }); stop.mockReturnValue({ run });",
      errors: [UNRESOLVED],
    },
    ...["const a = b; const b = a;", "const a = a;", "const a = a.b;", "const { a } = a;"].map((cycle) => ({
      name: `cyclic alias ${cycle}`,
      filename: FILE,
      code: `${VITEST}${cycle} const run = vi.fn(); vi.mock('./jobs', () => ({ a })); a.mockReturnValue({ run });`,
      errors: SUGGESTION(`${cycle} const run = vi.fn<ReturnType<typeof import("./jobs").a>["run"]>(); vi.mock('./jobs', () => ({ a })); a.mockReturnValue({ run });`),
    })),
    {
      name: "fluent mock keeps its module member",
      filename: FILE,
      code: VITEST + "const db = vi.hoisted(() => ({ select: vi.fn() })); vi.mock('./db', () => ({ select: db.select })); db.select.mockReturnValue(db);",
      errors: SUGGESTION("const db = vi.hoisted(() => ({ select: vi.fn<typeof import(\"./db\").select>() })); vi.mock('./db', () => ({ select: db.select })); db.select.mockReturnValue(db);"),
    },
    ...["a.mockReturnValue({ b }); b.mockReturnValue({ c }); z.mockReturnValue({ b });", "a.mockReturnValue({ b }); z.mockReturnValue({ b }); b.mockReturnValue({ c });"].map((order) => ({
      name: `result of an ambiguous mock: ${order}`,
      filename: FILE,
      code: `${VITEST}const a = vi.fn<A>(); const z = vi.fn<Z>(); const b = vi.fn<B>(); const c = vi.fn(); vi.mock('./x', () => ({ a, z })); ${order}`,
      errors: [UNRESOLVED],
    })),
    ...["vi.mocked(stop).mockReturnValue({ run });", "stop.mockImplementation(() => { return { run }; });", "stop.mockReturnValue([run]);",
      "local.mockReturnValue({ run });", "stop.mockReturnValue(run);", "const other = () => run;", "stop.mockReturnValue({ ...mocks });",
      "stop.mockReturnValue(flag ? run : null);", "stop.mockReturnValue(flag && run);", "stop.mockReturnValue(Promise.resolve(run));", "stop.mockImplementation(async () => await run);",
      "stop.mockReturnValue(run.mockReturnValue(2));", "stop.mockReturnValue(Object.assign(run, { x: 1 }));", "stop.client = run;", "class Client { run = run }",
      "const q = flag ? run : other; stop.mockReturnValue(q);", "let q; q = run;", "const q = run.mockReturnValue(1); stop.mockReturnValue(q);", "const { ...rest } = mocks;", "stop.mockReturnValue(mocks[key]);", "stop(run);", "stop.mockReturnValue(run.bind(null));", "export { run };", "var q = run; var q = run; stop(q);", "stop(run.mock);", "export const alias = run;", "export const alias = vi.mocked(run);", "export const { run: shared } = mocks;", "const [x] = mocks.run; stop(x);", "stop(run.withImplementation(f, g));"].map((use) => ({
      name: `another result makes the mock ambiguous: ${use}`,
      filename: FILE,
      code: `${VITEST}import { stop } from './b'; const local = vi.fn<Local>(); const mocks = vi.hoisted(() => ({ start: vi.fn<Start>(), run: vi.fn() })); const { run, start } = mocks; vi.mock('./a', () => ({ start })); start.mockReturnValue({ run }); ${use}`,
      errors: [UNRESOLVED],
    })),
    ...["run.mockReset();", "run.mockReset().mockReturnValue(1);", "expect(run).toHaveBeenCalled();", "expect(run.mock.calls).toEqual([]);", "run('x');", "const typed = vi.mocked(run); expect(typed).toHaveBeenCalled();"].map((use) => ({
      name: `an observed or reconfigured mock keeps its contract: ${use}`,
      filename: FILE,
      code: `${VITEST}const start = vi.fn<Start>(); const run = vi.fn(); vi.mock('./a', () => ({ start })); start.mockReturnValue({ run }); ${use}`,
      errors: SUGGESTION(`const start = vi.fn<Start>(); const run = vi.fn<ReturnType<typeof import("./a").start>["run"]>(); vi.mock('./a', () => ({ start })); start.mockReturnValue({ run }); ${use}`),
    })),
    {
      name: "nested destructuring hides later uses",
      filename: FILE,
      code: VITEST + "const { settings, settings: { list } } = vi.hoisted(() => ({ settings: { list: vi.fn() } })); vi.mock('./a', () => ({ settings })); register(list);",
      errors: [UNRESOLVED],
    },
    ...["b.mockReturnValue(a.mockReturnValue({ go: vi.fn().mockReturnValue(1) })); c.mockReturnValue({ b });", "c.mockReturnValue({ b }); b.mockReturnValue(a.mockReturnValue({ go: vi.fn().mockReturnValue(1) }));"].map((calls) => ({
      name: `a mock nested in two results is ambiguous: ${calls}`,
      filename: FILE,
      code: `${VITEST}const a = vi.fn<A>(); const b = vi.fn<B>(); const c = vi.fn<C>(); vi.mock('./x', () => ({ a, c })); ${calls}`,
      errors: [UNRESOLVED],
    })),
    {
      name: "a hoisted key named mock is not Vitest state",
      filename: FILE,
      code: VITEST + "const h = vi.hoisted(() => ({ mock: { run: vi.fn() } })); vi.mock('./a', () => ({ client: h })); stop(h.mock.run);",
      errors: [UNRESOLVED],
    },
    {
      name: "Object.assign onto a shared base",
      filename: FILE,
      code: VITEST + "const base = {}; const h = vi.hoisted(() => ({ toast: Object.assign(base, { error: vi.fn() }) })); vi.mock('./a', () => ({ toast: h.toast })); stop(base);",
      errors: [UNRESOLVED],
    },
    {
      name: "hoisted factory with a declaration after its return",
      filename: FILE,
      code: VITEST + "const { load } = vi.hoisted(() => { return { load: vi.fn() }; function unused() {} }); vi.mock('./a', () => ({ load }));",
      errors: SUGGESTION("const { load } = vi.hoisted(() => { return { load: vi.fn<typeof import(\"./a\").load>() }; function unused() {} }); vi.mock('./a', () => ({ load }));"),
    },
    {
      name: "exported mock may reach another collaborator",
      filename: FILE,
      code: VITEST + "const start = vi.fn<Start>(); export const run = vi.fn(); vi.mock('./a', () => ({ start })); start.mockReturnValue({ run });",
      errors: [UNRESOLVED],
    },
    ...["type load = string;", "namespace load {}"].map((declaration) => ({
      name: `a type sharing the mock's name: ${declaration}`,
      filename: FILE,
      code: `${VITEST}${declaration} const load = vi.fn(); vi.mock('./a', () => ({ load }));`,
      errors: SUGGESTION(`${declaration} const load = vi.fn<typeof import("./a").load>(); vi.mock('./a', () => ({ load }));`),
    })),
    {
      name: "one await for an async factory member",
      filename: FILE,
      code: VITEST + "const load = vi.fn(); vi.mock('./a', () => ({ start: async () => Promise.resolve({ load }) }));",
      errors: SUGGESTION("const load = vi.fn<Awaited<ReturnType<typeof import(\"./a\").start>>[\"load\"]>(); vi.mock('./a', () => ({ start: async () => Promise.resolve({ load }) }));"),
    },
    ...[
      ["let load = vi.fn();", "vi.mock('./a', () => ({ load })); beforeEach(() => { load = vi.fn<Load>(); });"],
      ["const m = { load: other }; const load = vi.fn();", "vi.mock('./a', () => ({ load, make: () => load })); m.load = load;"],
    ].map(([declared, rest]) => ({
      name: `a directly wired mock keeps its member: ${rest}`,
      filename: FILE,
      code: `${VITEST}${declared} ${rest}`,
      errors: SUGGESTION(`${declared.replace("vi.fn()", 'vi.fn<typeof import("./a").load>()')} ${rest}`),
    })),
    {
      name: "a directly wired member keeps its contract when its object is exported too",
      filename: FILE,
      code: VITEST + "const m = vi.hoisted(() => ({ load: vi.fn() })); vi.mock('./a', () => ({ load: m.load, default: m })); m.load = other;",
      errors: SUGGESTION("const m = vi.hoisted(() => ({ load: vi.fn<typeof import(\"./a\").load>() })); vi.mock('./a', () => ({ load: m.load, default: m })); m.load = other;"),
    },
    {
      name: "vi.mocked is transparent",
      filename: FILE,
      code: VITEST + "const start = vi.fn<Start>(); const run = vi.fn(); vi.mock('./jobs', () => ({ start })); vi.mocked(start).mockReturnValue({ run }); expect(run).toHaveBeenCalled();",
      errors: SUGGESTION("const start = vi.fn<Start>(); const run = vi.fn<ReturnType<typeof import(\"./jobs\").start>[\"run\"]>(); vi.mock('./jobs', () => ({ start })); vi.mocked(start).mockReturnValue({ run }); expect(run).toHaveBeenCalled();"),
    },
    {
      name: "a write through vi.mocked replaces the member",
      filename: FILE,
      code: VITEST + "const jobs = { start: vi.fn<Start>() }; const run = vi.fn(); vi.mock('./jobs', () => ({ start: jobs.start })); const typed = vi.mocked(jobs); typed.start = other; jobs.start.mockReturnValue({ run });",
      errors: [UNRESOLVED],
    },
    ...["a.mockReturnValue({ b });", "z.mockReturnValue({ b });", "b.mockReturnValue({ c });", "y.mockReturnValue({ c });"].map((_, start, calls) => ({
      name: `an ambiguous source makes its result ambiguous from call ${start}`,
      filename: FILE,
      code: `${VITEST}const a = vi.fn<A>(); const b = vi.fn<B>(); const y = vi.fn<Y>(); const z = vi.fn<Z>(); const c = vi.fn(); vi.mock('./x', () => ({ a, y, z })); ${[...calls.slice(start), ...calls.slice(0, start)].join(" ")}`,
      errors: [UNRESOLVED],
    })),
    ...["jobs.start = other;", "jobs['start'] = other;", "jobs[key] = other;", "Object.assign(jobs, { start: other });", "Object.assign(jobs, other);",
      "({ a: jobs.start } = other);", "[jobs.start = 1] = other;", "(jobs.start as any) = other;", "for (jobs.start of others) {}"].map((write) => ({
      name: `replaced object member has no single contract: ${write}`,
      filename: FILE,
      code: `${VITEST}const jobs = { start: vi.fn<Start>() }; const run = vi.fn(); vi.mock('./jobs', () => ({ start: jobs.start })); ${write} jobs.start.mockReturnValue({ run });`,
      errors: [UNRESOLVED],
    })),
    {
      name: "a write to a sibling member keeps the contract",
      filename: FILE,
      code: VITEST + "const jobs = vi.hoisted(() => ({ busy: false, start: vi.fn() })); vi.mock('./jobs', () => ({ start: jobs.start })); jobs.busy = true;",
      errors: SUGGESTION("const jobs = vi.hoisted(() => ({ busy: false, start: vi.fn<typeof import(\"./jobs\").start>() })); vi.mock('./jobs', () => ({ start: jobs.start })); jobs.busy = true;"),
    },
    {
      name: "Object.assign of a sibling member keeps the contract",
      filename: FILE,
      code: VITEST + "const jobs = vi.hoisted(() => ({ busy: false, start: vi.fn() })); vi.mock('./jobs', () => ({ start: jobs.start })); Object.assign(jobs, { busy: true });",
      errors: SUGGESTION("const jobs = vi.hoisted(() => ({ busy: false, start: vi.fn<typeof import(\"./jobs\").start>() })); vi.mock('./jobs', () => ({ start: jobs.start })); Object.assign(jobs, { busy: true });"),
    },
    {
      name: "Object.assign may overwrite a member of its target object",
      filename: FILE,
      code: VITEST + "const run = vi.fn(); vi.mock('./jobs', () => Object.assign({ go: run }, { go }));",
      errors: [UNRESOLVED],
    },
    {
      name: "quoted hoisted key",
      filename: FILE,
      code: VITEST + "const { 'x-y': load } = vi.hoisted(() => ({ 'x-y': vi.fn() })); vi.mock('./http', () => ({ load }));",
      errors: SUGGESTION("const { 'x-y': load } = vi.hoisted(() => ({ 'x-y': vi.fn<typeof import(\"./http\").load>() })); vi.mock('./http', () => ({ load }));"),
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
