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
