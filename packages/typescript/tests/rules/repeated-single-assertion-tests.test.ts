// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/repeated-single-assertion-tests.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const FILE = "/repo/src/parser.test.ts";
const IMPORTS = "import { it, expect, describe } from 'vitest';\n";
const CASES = [
  "it('empty', () => { expect(parse('')).toBe(0); });",
  "it('one', () => { expect(parse('a')).toBe(1); });",
  "it('two', () => { expect(parse('ab')).toBe(2); });",
] as const;
const REPEATED = CASES.join("\n");
const THREE_CASE_ERRORS = [
  { messageId: "repeatedSingleAssertionTests", data: { count: "3" } },
  { messageId: "repeatedSingleAssertionTests", data: { count: "3" } },
] as const;

ruleTester().run("repeated-single-assertion-tests", rule, {
  valid: [
    { name: "requires three consecutive cases", filename: FILE, code: IMPORTS + CASES.slice(0, 2).join("\n") },
    { name: "preserves separate suites", filename: FILE, code: IMPORTS + CASES.map((source, index) => `describe('${index}', () => { ${source} });`).join("\n") },
    { name: "preserves intervening setup", filename: FILE, code: IMPORTS + CASES.join("\nprepare();\n") },
    { name: "preserves callback fixture", filename: FILE, code: IMPORTS + REPEATED.replaceAll("() =>", "(fixture) =>") },
    { name: "preserves test modifiers", filename: FILE, code: IMPORTS + REPEATED.replaceAll("it(", "it.concurrent(") },
    { name: "preserves asynchronous callback", filename: FILE, code: IMPORTS + REPEATED.replaceAll("() =>", "async () =>") },
    { name: "preserves dynamic input", filename: FILE, code: IMPORTS + REPEATED.replace("parse('a')", "parse(value)") },
    { name: "preserves distinct matchers", filename: FILE, code: IMPORTS + REPEATED.replace("toBe(1)", "toEqual(1)") },
    {
      name: "distinguishes null and regular expression inputs", filename: FILE,
      code: IMPORTS + `it('disabled', () => { expect(width(null)).toBe(0); });
it('one character', () => { expect(width(/a/)).toBe(1); });
it('two characters', () => { expect(width(/aa/)).toBe(2); });`,
    },
    {
      name: "distinguishes null and regular expression expectations", filename: FILE,
      code: IMPORTS + `it('empty selector', () => { expect(selector('')).toEqual(null); });
it('one character selector', () => { expect(selector('a')).toEqual(/a/); });
it('two character selector', () => { expect(selector('aa')).toEqual(/aa/); });`,
    },
    {
      name: "distinguishes an encoded key from two object properties", filename: FILE,
      code: IMPORTS + `it('one encoded key', () => { expect(keyCount({ 'min:literal:number,max': 1 })).toBe(1); });
it('two range keys', () => { expect(keyCount({ min: 2, max: 3 })).toBe(2); });
it('one encoded key with another value', () => { expect(keyCount({ 'min:literal:number,max': 4 })).toBe(1); });`,
    },
    { name: "preserves additional assertion", filename: FILE, code: IMPORTS + REPEATED.replace("toBe(1);", "toBe(1); expect(other()).toBe(1);") },
    { name: "preserves case rationale", filename: FILE, code: IMPORTS + CASES.join("\n// distinct collection contract\n") },
    { name: "requires distinct titles", filename: FILE, code: IMPORTS + REPEATED.replace("'two'", "'one'") },
    { name: "requires changing values", filename: FILE, code: IMPORTS + REPEATED.replace("parse('a')).toBe(1)", "parse('')).toBe(0)").replace("parse('ab')).toBe(2)", "parse('')).toBe(0)") },
    { name: "requires a Vitest import", filename: FILE, code: REPEATED },
    { name: "excludes other frameworks", filename: FILE, code: IMPORTS.replace("vitest", "@jest/globals") + REPEATED },
    { name: "excludes shadowed test registration", filename: FILE, code: IMPORTS + `function register(it: Function) { ${REPEATED} }` },
    { name: "excludes production paths", filename: "/repo/src/parser.ts", code: IMPORTS + REPEATED },
    { name: "accepts a named case table", filename: FILE, code: IMPORTS + "it.each([['empty', '', 0], ['one', 'a', 1], ['two', 'ab', 2]])('%s', (_name, input, expected) => { expect(parse(input)).toBe(expected); });" },
  ],
  invalid: [
    {
      name: "a fourth declaration adds a third finding", filename: FILE,
      code: IMPORTS + REPEATED + "\nit('three', () => { expect(parse('abc')).toBe(3); });",
      errors: [
        { messageId: "repeatedSingleAssertionTests", data: { count: "4" } },
        { messageId: "repeatedSingleAssertionTests", data: { count: "4" } },
        { messageId: "repeatedSingleAssertionTests", data: { count: "4" } },
      ],
    },
    { name: "reports a top-level case family", filename: FILE, code: IMPORTS + REPEATED, errors: [...THREE_CASE_ERRORS] },
    { name: "reports within one suite", filename: FILE, code: IMPORTS + `describe('parse', () => { ${REPEATED} });`, errors: [...THREE_CASE_ERRORS] },
    { name: "recognizes imported aliases", filename: FILE, code: IMPORTS.replace("it,", "it as check,") + REPEATED.replaceAll("it(", "check("), errors: [...THREE_CASE_ERRORS] },
    { name: "preserves literal object keys and varies values", filename: FILE, code: IMPORTS + REPEATED.replace("parse('')", "parse({ input: '' })").replace("parse('a')", "parse({ input: 'a' })").replace("parse('ab')", "parse({ input: 'ab' })"), errors: [...THREE_CASE_ERRORS] },
    {
      name: "reports a regular expression family with varying patterns and flags", filename: FILE,
      code: IMPORTS + `it('one character', () => { expect(width(/a/)).toBe(1); });
it('two characters', () => { expect(width(/aa/)).toBe(2); });
it('ignores case', () => { expect(width(/a/i)).toBe(1); });`,
      errors: [...THREE_CASE_ERRORS],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["repeated-single-assertion-tests"])).resolves.toBeGreaterThan(0);
});
