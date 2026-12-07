// vitest: shared-module-graph
import rule from "../../src/rules/repeated-wide-object-argument-in-test.js";
import { ruleTester } from "./_tester.js";

const FILE = "call.test.ts";
const HEAD = "import { it } from 'vitest'; import { createCall } from './calls'; ";
const TESTS = "it('a', () => createCall({ a, b, c, d, e, f, g: 1 })); it('b', () => createCall({ a, b, c, d, e, f, g: 2 })); it('c', () => createCall({ a, b, c, d, e, f, g: 3 }));";

ruleTester().run("repeated-wide-object-argument-in-test", rule, {
  valid: [
    { name: "one case uses a different shape", filename: FILE, code: HEAD + TESTS.replace("g: 3", "other: 3") },
    { name: "shape comes from a shared fixture", filename: FILE, code: HEAD + TESTS.replaceAll("a, b, c, d, e, f, ", "...defaults, ") },
  ],
  invalid: [
    { name: "repeated seven-key input", filename: FILE, code: HEAD + TESTS, errors: [{ messageId: "repeatedArgument" }] },
  ],
});
