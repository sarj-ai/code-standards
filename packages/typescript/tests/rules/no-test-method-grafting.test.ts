// vitest: shared-module-graph
import rule from "../../src/rules/no-test-method-grafting.js";
import { ruleTester } from "./_tester.js";

const FILE = "store.test.ts";
const VITEST = "import { vi } from 'vitest'; ";

ruleTester().run("no-test-method-grafting", rule, {
  valid: [
    { name: "callable fixture field", filename: FILE, code: "const input = { now: () => 1 }; input.now = () => 2;" },
    { name: "unproved factory output", filename: FILE, code: VITEST + "const store = getStore(); store.save = vi.fn();" },
    { name: "retains the typed mock", filename: FILE, code: VITEST + "const store = { save: vi.fn<Store['save']>() }; store.save.mockResolvedValue(saved);" },
  ],
  invalid: [
    { name: "existing typed mock", filename: FILE, code: VITEST + "const store = { save: vi.fn<Store['save']>() }; store.save = vi.fn();", errors: [{ messageId: "graftedMethod" }] },
    { name: "local constructed method", filename: FILE, code: "class Store { save() { return 1; } } const store = new Store(); store.save = () => 2;", errors: [{ messageId: "graftedMethod" }] },
    { name: "literal method through a stable alias", filename: FILE, code: "const store = { save() { return 1; } }; const alias = store; alias.save = () => 2;", errors: [{ messageId: "graftedMethod" }] },
  ],
});
