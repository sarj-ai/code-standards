// vitest: shared-module-graph
import rule from "../../src/rules/duplicate-test-body.js";
import { ruleTester, withDefaults } from "./_tester.js";

const TEST_FILE = "/repo/src/user.test.ts";
const PARAMETERIZED_CASES_SOURCE =
  "test.each(['a', 'b'])('accepts %s', (value) => { const result = parse(value); expect(result.ok).toBe(true); expect(result.value).toBe(value); });";
const COPIED_SIBLING_TESTS_SOURCE =
  "test('accepts a', () => { const value = 'a'; const result = parse(value); expect(result.ok).toBe(true); expect(result.value).toBe(value); });\ntest('accepts b', () => { const value = 'b'; const result = parse(value); expect(result.ok).toBe(true); expect(result.value).toBe(value); });";

ruleTester().run("duplicate-test-body", rule, withDefaults({ filename: TEST_FILE }, {
  valid: [
    { name: "preserves readonly tuple assertions as type contracts", code: 'test("one", () => { const value = ["a"] as const; const result = parse(value); expect(result.ok).toBe(true); expect(result.value).toBe(value); });\ntest("two", () => { const value = ["b"]; const result = parse(value); expect(result.ok).toBe(true); expect(result.value).toBe(value); });' },
    { name: "preserves distinct explicit type assertions", code: 'test("one", () => { const value = "a" as FirstInput; const result = parse(value); expect(result.ok).toBe(true); expect(result.value).toBe(value); });\ntest("two", () => { const value = "b" as SecondInput; const result = parse(value); expect(result.ok).toBe(true); expect(result.value).toBe(value); });' },
    { name: "preserves different assertion contracts in no-substitution templates", code: 'test(`one`, () => { const result = run(`a`); expect(result.ok).toBe(true); expect(result.value).toBe(`first`); });\ntest(`two`, () => { const result = run(`b`); expect(result.ok).toBe(true); expect(result.value).toBe(`second`); });' },
    { name: "preserves distinct interpolated template dependencies", code: 'test(`one`, () => { const result = run(`${first}`); expect(result.ok).toBe(true); expect(result.value).toBe(result); });\ntest(`two`, () => { const result = run(`${second}`); expect(result.ok).toBe(true); expect(result.value).toBe(result); });' },

    { name: "native named node:assert equal: distinct contracts", code: "import {test} from 'node:test';import {equal as verify} from 'node:assert';test('a',()=>{const result=read('a');verify(result.code, \"a\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"b\"); verify(result.size, 2);});" },
    { name: "native named node:assert strictEqual: distinct contracts", code: "import {test} from 'node:test';import {strictEqual as verify} from 'node:assert';test('a',()=>{const result=read('a');verify(result.code, \"a\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"b\"); verify(result.size, 2);});" },
    { name: "native named node:assert deepEqual: distinct contracts", code: "import {test} from 'node:test';import {deepEqual as verify} from 'node:assert';test('a',()=>{const result=read('a');verify(result.code, \"a\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"b\"); verify(result.size, 2);});" },
    { name: "native named node:assert deepStrictEqual: distinct contracts", code: "import {test} from 'node:test';import {deepStrictEqual as verify} from 'node:assert';test('a',()=>{const result=read('a');verify(result.code, \"a\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"b\"); verify(result.size, 2);});" },
    { name: "native named node:assert ok: distinct contracts", code: "import {test} from 'node:test';import {ok as verify} from 'node:assert';test('a',()=>{const result=read('a');verify(result.code === \"a\"); verify(result.size === 1);});test('b',()=>{const result=read('b');verify(result.code === \"b\"); verify(result.size === 2);});" },
    { name: "native named node:assert/strict equal: distinct contracts", code: "import {test} from 'node:test';import {equal as verify} from 'node:assert/strict';test('a',()=>{const result=read('a');verify(result.code, \"a\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"b\"); verify(result.size, 2);});" },
    { name: "native named node:assert/strict strictEqual: distinct contracts", code: "import {test} from 'node:test';import {strictEqual as verify} from 'node:assert/strict';test('a',()=>{const result=read('a');verify(result.code, \"a\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"b\"); verify(result.size, 2);});" },
    { name: "native named node:assert/strict deepEqual: distinct contracts", code: "import {test} from 'node:test';import {deepEqual as verify} from 'node:assert/strict';test('a',()=>{const result=read('a');verify(result.code, \"a\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"b\"); verify(result.size, 2);});" },
    { name: "native named node:assert/strict deepStrictEqual: distinct contracts", code: "import {test} from 'node:test';import {deepStrictEqual as verify} from 'node:assert/strict';test('a',()=>{const result=read('a');verify(result.code, \"a\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"b\"); verify(result.size, 2);});" },
    { name: "native named node:assert/strict ok: distinct contracts", code: "import {test} from 'node:test';import {ok as verify} from 'node:assert/strict';test('a',()=>{const result=read('a');verify(result.code === \"a\"); verify(result.size === 1);});test('b',()=>{const result=read('b');verify(result.code === \"b\"); verify(result.size === 2);});" },
    { name: "assertion provenance: named-expect-different-literal-contract", code: "import {test,expect as verify} from 'vitest';test('a',()=>{const value=parse('a');verify(value).toBe('a');cleanup();});test('b',()=>{const value=parse('b');verify(value).toBe('b');cleanup();});" },
    { name: "assertion provenance: named-expect-assertions-only", code: "import {test,expect as verify} from 'vitest';test('a',()=>{verify(value).toBe('a');verify(value).toBe('a');verify(value).toBe('a');});test('b',()=>{verify(value).toBe('b');verify(value).toBe('b');verify(value).toBe('b');});" },
    { name: "assertion provenance: named-vitest-assert-different-literal-contract", code: "import {test,assert as verify} from 'vitest';test('a',()=>{const value=parse('a');verify.equal(value,'a');cleanup();});test('b',()=>{const value=parse('b');verify.equal(value,'b');cleanup();});" },
    { name: "assertion provenance: named-vitest-assert-assertions-only", code: "import {test,assert as verify} from 'vitest';test('a',()=>{verify.equal(value,'a');verify.equal(value,'a');verify.equal(value,'a');});test('b',()=>{verify.equal(value,'b');verify.equal(value,'b');verify.equal(value,'b');});" },
    { name: "assertion provenance: node-strict-alias-different-literal-contract", code: "import {test} from 'node:test';import {strict as verify} from 'node:assert';test('a',()=>{const value=parse('a');verify.equal(value,'a');cleanup();});test('b',()=>{const value=parse('b');verify.equal(value,'b');cleanup();});" },
    { name: "assertion provenance: node-strict-alias-assertions-only", code: "import {test} from 'node:test';import {strict as verify} from 'node:assert';test('a',()=>{verify.equal(value,'a');verify.equal(value,'a');verify.equal(value,'a');});test('b',()=>{verify.equal(value,'b');verify.equal(value,'b');verify.equal(value,'b');});" },
    { name: "assertion provenance: node-default-assert-different-literal-contract", code: "import {test} from 'node:test';import verify from 'node:assert/strict';test('a',()=>{const value=parse('a');verify.equal(value,'a');cleanup();});test('b',()=>{const value=parse('b');verify.equal(value,'b');cleanup();});" },
    { name: "assertion provenance: node-default-assert-assertions-only", code: "import {test} from 'node:test';import verify from 'node:assert/strict';test('a',()=>{verify.equal(value,'a');verify.equal(value,'a');verify.equal(value,'a');});test('b',()=>{verify.equal(value,'b');verify.equal(value,'b');verify.equal(value,'b');});" },

    { name: "binding ownership: duplicate-suite-alias", code: "import {describe as test} from 'vitest';test('a',()=>{seed('a');run('a');cleanup('a');});test('b',()=>{seed('b');run('b');cleanup('b');});" },
    { name: "binding ownership: duplicate-unrelated", code: "import {test} from './model.js';test('a',()=>{seed('a');run('a');cleanup('a');});test('b',()=>{seed('b');run('b');cleanup('b');});" },
    { name: "binding ownership: namespace-runner-outside-contract", code: "import * as runner from 'vitest';runner.test('a',()=>{seed('a');run('a');cleanup('a')});runner.test('b',()=>{seed('b');run('b');cleanup('b')});" },

    { name: "does not treat imported describe alias as test", code: "import {describe as test} from 'vitest'; test('a', () => {seed('a'); run('a'); cleanup('a');}); test('b', () => {seed('b'); run('b'); cleanup('b');});" },
    {
      name: "allows fewer than three statements",
      code: `test('one', () => { const result = parse('a'); expect(result).toBe('a'); });
test('two', () => { const result = parse('b'); expect(result).toBe('b'); });`,
    },
    {
      name: "allows structurally different bodies",
      code: `test('creates', () => { const result = create('a'); expect(result.ok).toBe(true); expect(result.id).toBe('a'); });
test('rejects', () => { const result = create('b'); expect(result.ok).toBe(false); expect(result.error).toBe('bad'); });`,
    },
    {
      name: "does not compare tests in different suites",
      code: `describe('one', () => { test('a', () => { const x = parse('a'); expect(x.ok).toBe(true); expect(x.value).toBe('a'); }); });
describe('two', () => { test('b', () => { const x = parse('b'); expect(x.ok).toBe(true); expect(x.value).toBe('b'); }); });`,
    },
    {
      name: "allows existing parameterization",
      code: PARAMETERIZED_CASES_SOURCE,
    },
    {
      name: "does not treat suites or hooks as tests",
      code: `test.describe('one', () => { seed('a'); run('a'); cleanup('a'); });
test.describe('two', () => { seed('b'); run('b'); cleanup('b'); });
test.beforeEach(() => { seed('a'); run('a'); cleanup('a'); });`,
    },
    {
      name: "does not combine incompatible runner modifiers",
      code: `test('one', () => { const x = parse('a'); expect(x.ok).toBe(true); expect(x.value).toBe('a'); });
test.skip('two', () => { const x = parse('b'); expect(x.ok).toBe(true); expect(x.value).toBe('b'); });
test.concurrent('three', () => { const x = parse('c'); expect(x.ok).toBe(true); expect(x.value).toBe('c'); });`,
    },
    {
      name: "allows computed each parameterization",
      code: `test["each"](['a'])('one', (value) => { const x = parse(value); expect(x.ok).toBe(true); expect(x.value).toBe(value); });
test["each"](['b'])('two', (value) => { const x = parse(value); expect(x.ok).toBe(true); expect(x.value).toBe(value); });`,
    },
    {
      name: "preserves runner options and timeouts",
      code: `test('fast', () => { const x = parse('a'); expect(x.ok).toBe(true); expect(x.value).toBe('a'); }, 100);
test('slow', () => { const x = parse('b'); expect(x.ok).toBe(true); expect(x.value).toBe('b'); }, 10000);`,
    },
    {
      name: "preserves inline snapshots at their callsites",
      code: `test('one', () => { const x = parse('a'); expect(x.ok).toBe(true); expect(x).toMatchInlineSnapshot('a'); });
test('two', () => { const x = parse('b'); expect(x.ok).toBe(true); expect(x).toMatchInlineSnapshot('b'); });`,
    },
    {
      name: "preserves materially different comments",
      code: `test('one', () => { const x = parse('a'); /* legacy wire format */ expect(x.ok).toBe(true); expect(x.value).toBe('a'); });
test('two', () => { const x = parse('b'); /* new wire format */ expect(x.ok).toBe(true); expect(x.value).toBe('b'); });`,
    },
    {
      name: "preserves different assertion contracts",
      code: `test('heading', () => { const view = renderPage(); expect(view.getByRole('heading')).toBeVisible(); expect(view.queryByText('done')).toBeNull(); });
test('completion', () => { const view = renderPage(); expect(view.getByRole('progressbar')).toBeVisible(); expect(view.queryByText('pending')).toBeNull(); });`,
    },
    {
      name: "allows straight-line assertion partitions",
      code: `test('numeric forms', () => { expect(parse('1')).toBe(1); expect(parse('1.0')).toBe(1); expect(parse('1e0')).toBe(1); });
test('boolean forms', () => { expect(parse('true')).toBe(true); expect(parse('TRUE')).toBe(true); expect(parse('yes')).toBe(true); });`,
    },
    {
      name: "preserves multiline fixture documents",
      code: "test('one', () => { const x = parse(`first\\nfixture document that must remain distinct because it carries semantics`); expect(x.ok).toBe(true); expect(x.value).toBe('a'); });\ntest('two', () => { const x = parse(`second\\nfixture document that must remain distinct because it carries semantics`); expect(x.ok).toBe(true); expect(x.value).toBe('b'); });",
    },
    {
      name: "does not parameterize compile-time type contracts",
      code: `it('infers status 400', () => { const req = client.posts.$post; type Actual = InferResponseType<typeof req, 400>; type Expected = { error: 'Bad request' }; type Verify = Expect<Equal<Expected, Actual>>; });
it('infers status 401', () => { const req = client.posts.$post; type Actual = InferResponseType<typeof req, 401>; type Expected = { error: 'Unauthorized' }; type Verify = Expect<Equal<Expected, Actual>>; });`,
    },
    {
      name: "ignores production files",
      filename: "/repo/src/user.ts",
      code: `run('one', () => { const x = parse('a'); save(x); return x; });
run('two', () => { const x = parse('b'); save(x); return x; });`,
    },
    {
      name: "ignores generated test paths",
      filename: "/repo/src/generated/user.test.ts",
      code: COPIED_SIBLING_TESTS_SOURCE,
    },
    {
      name: "ignores generated test headers",
      code: `// @generated\n${COPIED_SIBLING_TESTS_SOURCE}`,
    },
    {
      name: "ignores a locally defined function named test",
      code: `function test(_name: string, callback: () => void) { callback(); }
test('one', () => { const x = parse('a'); save(x); cleanup(x); });
test('two', () => { const x = parse('b'); save(x); cleanup(x); });`,
    },
    {
      name: "ignores a locally defined function named it",
      code: `const it = (_name: string, callback: () => void) => callback();
it('one', () => { const x = parse('a'); save(x); cleanup(x); });
it('two', () => { const x = parse('b'); save(x); cleanup(x); });`,
    },
    {
      name: "ignores test imported from a non-runner module",
      code: `import { test } from './application-test-helper';
test('one', () => { const x = parse('a'); save(x); cleanup(x); });
test('two', () => { const x = parse('b'); save(x); cleanup(x); });`,
    },
  ],
  invalid: [
    { name: "port regression: an inline-snapshot test does not change the next test's fingerprint", code: "test('snap', () => { const x = parse('s'); expect(x.ok).toBe(true); expect(x).toMatchInlineSnapshot('s'); });\ntest('a', () => { const result = run('a'); expect(result.ok).toBe(true); expect(result.value).toBe(result); });\ntest('b', () => { const result = run('b'); expect(result.ok).toBe(true); expect(result.value).toBe(result); });", errors: [{ messageId: "duplicateTestBody", line: 3 }] },
    { name: "normalizes const assertions without hiding input-only copied tests", code: 'test(("accepts a" as const), () => { const value = ("a" as const); const result = parse(value); expect(result.ok).toBe((true as const)); expect(result.value).toBe(value); });\ntest(("accepts b" as const), () => { const value = ("b" as const); const result = parse(value); expect(result.ok).toBe((true as const)); expect(result.value).toBe(value); });', errors: [{ messageId: "duplicateTestBody" }] },
    { name: "normalizes no-substitution templates like short string inputs", code: 'test(`accepts a`, () => { const value = `a`; const result = parse(value); expect(result.ok).toBe(true); expect(result.value).toBe(value); });\ntest(`accepts b`, () => { const value = `b`; const result = parse(value); expect(result.ok).toBe(true); expect(result.value).toBe(value); });', errors: [{ messageId: "duplicateTestBody" }] },
    { name: "normalizes equivalent quoted and template input forms", code: 'test("accepts a", () => { const value = "a"; const result = parse(value); expect(result.ok).toBe(true); expect(result.value).toBe(value); });\ntest(`accepts b`, () => { const value = `b`; const result = parse(value); expect(result.ok).toBe(true); expect(result.value).toBe(value); });', errors: [{ messageId: "duplicateTestBody" }] },

    { name: "native named node:assert equal: copied setup", code: "import {test} from 'node:test';import {equal as verify} from 'node:assert';test('a',()=>{const result=read('a');verify(result.code, \"same\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"same\"); verify(result.size, 1);});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "native named node:assert strictEqual: copied setup", code: "import {test} from 'node:test';import {strictEqual as verify} from 'node:assert';test('a',()=>{const result=read('a');verify(result.code, \"same\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"same\"); verify(result.size, 1);});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "native named node:assert deepEqual: copied setup", code: "import {test} from 'node:test';import {deepEqual as verify} from 'node:assert';test('a',()=>{const result=read('a');verify(result.code, \"same\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"same\"); verify(result.size, 1);});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "native named node:assert deepStrictEqual: copied setup", code: "import {test} from 'node:test';import {deepStrictEqual as verify} from 'node:assert';test('a',()=>{const result=read('a');verify(result.code, \"same\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"same\"); verify(result.size, 1);});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "native named node:assert ok: copied setup", code: "import {test} from 'node:test';import {ok as verify} from 'node:assert';test('a',()=>{const result=read('a');verify(result.code === \"same\"); verify(result.size === 1);});test('b',()=>{const result=read('b');verify(result.code === \"same\"); verify(result.size === 1);});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "native named node:assert/strict equal: copied setup", code: "import {test} from 'node:test';import {equal as verify} from 'node:assert/strict';test('a',()=>{const result=read('a');verify(result.code, \"same\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"same\"); verify(result.size, 1);});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "native named node:assert/strict strictEqual: copied setup", code: "import {test} from 'node:test';import {strictEqual as verify} from 'node:assert/strict';test('a',()=>{const result=read('a');verify(result.code, \"same\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"same\"); verify(result.size, 1);});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "native named node:assert/strict deepEqual: copied setup", code: "import {test} from 'node:test';import {deepEqual as verify} from 'node:assert/strict';test('a',()=>{const result=read('a');verify(result.code, \"same\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"same\"); verify(result.size, 1);});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "native named node:assert/strict deepStrictEqual: copied setup", code: "import {test} from 'node:test';import {deepStrictEqual as verify} from 'node:assert/strict';test('a',()=>{const result=read('a');verify(result.code, \"same\"); verify(result.size, 1);});test('b',()=>{const result=read('b');verify(result.code, \"same\"); verify(result.size, 1);});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "native named node:assert/strict ok: copied setup", code: "import {test} from 'node:test';import {ok as verify} from 'node:assert/strict';test('a',()=>{const result=read('a');verify(result.code === \"same\"); verify(result.size === 1);});test('b',()=>{const result=read('b');verify(result.code === \"same\"); verify(result.size === 1);});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "assertion provenance: named-expect-same-assertion-with-copied-setup", code: "import {test,expect as verify} from 'vitest';test('a',()=>{const value=parse('a');verify(value).toBe('same');cleanup();});test('b',()=>{const value=parse('b');verify(value).toBe('same');cleanup();});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "assertion provenance: named-vitest-assert-same-assertion-with-copied-setup", code: "import {test,assert as verify} from 'vitest';test('a',()=>{const value=parse('a');verify.equal(value,'same');cleanup();});test('b',()=>{const value=parse('b');verify.equal(value,'same');cleanup();});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "assertion provenance: node-strict-alias-same-assertion-with-copied-setup", code: "import {test} from 'node:test';import {strict as verify} from 'node:assert';test('a',()=>{const value=parse('a');verify.equal(value,'same');cleanup();});test('b',()=>{const value=parse('b');verify.equal(value,'same');cleanup();});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "assertion provenance: node-default-assert-same-assertion-with-copied-setup", code: "import {test} from 'node:test';import verify from 'node:assert/strict';test('a',()=>{const value=parse('a');verify.equal(value,'same');cleanup();});test('b',()=>{const value=parse('b');verify.equal(value,'same');cleanup();});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "assertion provenance: local-expect-copied-setup", code: "import {test} from 'vitest';const expect=(value)=>consume(value);test('a',()=>{expect('a');run('a');cleanup('a');});test('b',()=>{expect('b');run('b');cleanup('b');});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "assertion provenance: local-expect-substantial-copied-local-calls", code: "import {test} from 'vitest';const expect=(value)=>consume(value);test('a',()=>{expect('a');expect('a');expect('a');});test('b',()=>{expect('b');expect('b');expect('b');});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "assertion provenance: unrelated-expect-copied-setup", code: "import {test} from 'vitest';import {expect} from './application.js';test('a',()=>{expect('a');run('a');cleanup('a');});test('b',()=>{expect('b');run('b');cleanup('b');});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "assertion provenance: unrelated-expect-substantial-copied-local-calls", code: "import {test} from 'vitest';import {expect} from './application.js';test('a',()=>{expect('a');expect('a');expect('a');});test('b',()=>{expect('b');expect('b');expect('b');});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "assertion provenance: local-assert-copied-setup", code: "import {test} from 'vitest';const assert=(value)=>consume(value);test('a',()=>{assert('a');run('a');cleanup('a');});test('b',()=>{assert('b');run('b');cleanup('b');});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },
    { name: "assertion provenance: local-assert-substantial-copied-local-calls", code: "import {test} from 'vitest';const assert=(value)=>consume(value);test('a',()=>{assert('a');assert('a');assert('a');});test('b',()=>{assert('b');assert('b');assert('b');});", errors: [{ messageId: "duplicateTestBody", suggestions: [] }] },

    { name: "binding ownership: duplicate-original", code: "import {test} from 'vitest';test('a',()=>{seed('a');run('a');cleanup('a');});test('b',()=>{seed('b');run('b');cleanup('b');});", errors: [{ messageId: "duplicateTestBody" }] },
    { name: "binding ownership: duplicate-renamed", code: "import {test as check} from 'vitest';check('a',()=>{seed('a');run('a');cleanup('a');});check('b',()=>{seed('b');run('b');cleanup('b');});", errors: [{ messageId: "duplicateTestBody" }] },
    { name: "binding ownership: duplicate-node-default", code: "import check from 'node:test';check('a',()=>{seed('a');run('a');cleanup('a');});check('b',()=>{seed('b');run('b');cleanup('b');});", errors: [{ messageId: "duplicateTestBody" }] },

    { name: "preserves default node test ownership", code: "import test from 'node:test'; test('a', () => {seed('a'); run('a'); cleanup('a');}); test('b', () => {seed('b'); run('b'); cleanup('b');});", errors: [{messageId: "duplicateTestBody"}] },
    {
      name: "reports the later sibling whose body differs only by case literals",
      code: COPIED_SIBLING_TESTS_SOURCE,
      errors: [{ messageId: "duplicateTestBody", line: 2 }],
    },
    {
      name: "reports every additional copy after the first",
      code: `it('one', async () => { const x = await load(1); expect(x.ok).toBe(true); expect(x.id).toBeDefined(); });
it('two', async () => { const x = await load(2); expect(x.ok).toBe(true); expect(x.id).toBeDefined(); });
it('three', async () => { const x = await load(3); expect(x.ok).toBe(true); expect(x.id).toBeDefined(); });`,
      errors: [
        { messageId: "duplicateTestBody", line: 2 },
        { messageId: "duplicateTestBody", line: 3 },
      ],
    },
    {
      name: "reports exact copies as well as literal variants",
      filename: "/repo/tests/parse.ts",
      code: `test('one', () => { const x = parse(input); expect(x.ok).toBe(true); expect(x.value).toBe(input); });
test('two', () => { const x = parse(input); expect(x.ok).toBe(true); expect(x.value).toBe(input); });`,
      errors: [{ messageId: "duplicateTestBody", line: 2 }],
    },
    {
      name: "reports non-adjacent duplicate siblings",
      code: `test('first parse', () => { const x = parse('a'); expect(x.ok).toBe(true); expect(x.value).toBeDefined(); });
test('unrelated behavior', () => { const record = createRecord(); save(record); expect(record.id).toBeDefined(); });
test('second parse', () => { const x = parse('b'); expect(x.ok).toBe(true); expect(x.value).toBeDefined(); });`,
      errors: [{ messageId: "duplicateTestBody", line: 3 }],
    },
  ],
}));
