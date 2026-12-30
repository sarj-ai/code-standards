import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-null-and-undefined-comparison.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, ruleTester, typed, untyped } from "./_tester.js";

function error(name: string, operator: "==" | "!=") {
  return { messageId: "noNullAndUndefinedComparison", data: { name, operator } };
}

ruleTester().run("no-null-and-undefined-comparison", rule, untyped({
  valid: [
    { name: "already uses == null", code: "declare const x: string | null | undefined;\nif (x == null) {}" },
    { name: "already uses != null", code: "declare const x: string | null | undefined;\nif (x != null) {}" },
    { name: "single null check", code: "declare const x: string | null | undefined;\nif (x === null) {}" },
    { name: "single undefined check", code: "declare const x: string | null | undefined;\nif (x === undefined) {}" },
    { name: "member access (getter may differ across reads)", code: "declare const obj: { x: string | null | undefined };\nif (obj.x === null || obj.x === undefined) {}" },
    { name: "local initialized from document.all", code: "const all = document.all;\nif (all === null || all === undefined) {}" },
    { name: "local assigned from window.document.all", code: "let all: unknown;\nall = window.document.all;\nif (all === null || all === undefined) {}" },
    { name: "destructured document.all", code: "const { all } = document;\nif (all === null || all === undefined) {}" },
    { name: "conditional document.all initializer", code: "declare const cond: boolean;\nconst all = cond ? document.all : null;\nif (all === null || all === undefined) {}" },
    { name: "parameter annotated as HTMLAllCollection", code: "function check(all: HTMLAllCollection | null | undefined) { return all === null || all === undefined; }" },
    { name: "parameter annotated as Readonly<HTMLAllCollection>", code: "function check(all: Readonly<HTMLAllCollection> | null | undefined) { return all === null || all === undefined; }" },
    { name: "parameter annotated as globalThis.HTMLAllCollection", code: "function check(all: globalThis.HTMLAllCollection | null | undefined) { return all === null || all === undefined; }" },
    { name: "parameter annotated as typeof document.all", code: "function check(all: typeof document.all | null | undefined) { return all === null || all === undefined; }" },
    { name: "shadowed undefined parameter", code: "function check(x: unknown, undefined: unknown) { return x === null || x === undefined; }" },
    { name: "shadowed undefined local", code: "function check(x: unknown) { const undefined = 1; return x === null || x === undefined; }" },
    { name: "inside with statement (getters, shadowed undefined, or document.all)", code: "var x = null;\nvar obj = {};\nwith (obj) { if (x === null || x === undefined) {} }", filename: "legacy.js", languageOptions: { parserOptions: { lang: "js" }, sourceType: "script" } },
    { name: "different identifiers", code: "declare const a: unknown;\ndeclare const b: unknown;\nif (a === null || b === undefined) {}" },
    { name: "non-adjacent terms with intervening condition", code: "declare const x: string | null | undefined;\ndeclare const check: () => boolean;\nif (x === null || check() || x === undefined) {}" },
    { name: "mismatched logical operator && with ===", code: "declare const x: unknown;\nif (x === null && x === undefined) {}" },
    { name: "mismatched logical operator || with !==", code: "declare const x: unknown;\nif (x !== null || x !== undefined) {}" },
    { name: "duplicate null comparison", code: "declare const x: string | null | undefined;\nif (x === null || x === null) {}" },
    { name: "duplicate undefined comparison", code: "declare const x: string | null | undefined;\nif (x === undefined || x === undefined) {}" },
    { name: "undefined compared to null and undefined", code: "if (undefined === null || undefined === undefined) {}" },
    { name: "mixed && and || precedence boundary", code: "declare const a: boolean;\ndeclare const x: unknown;\nif (a && x === null || x === undefined) {}" },
    { name: "mixed || and && precedence boundary", code: "declare const b: boolean;\ndeclare const x: unknown;\nif (x === null || x === undefined && b) {}" },
    { name: "erased type cast on operand", code: "declare const x: unknown;\nif ((x as string | null) === null || x === undefined) {}" },
    { name: "call expression", code: "declare function get(): string | null | undefined;\nif (get() === null || get() === undefined) {}" },
    { name: "generated file", code: "// @generated\ndeclare const x: string | null | undefined;\nif (x === null || x === undefined) {}" },
  ],
  invalid: [
    {
      name: "null then undefined with ||",
      code: "declare const x: string | null | undefined;\nif (x === null || x === undefined) {}",
      output: "declare const x: string | null | undefined;\nif (x == null) {}",
      errors: [error("x", "==")],
    },
    {
      name: "undefined then null with ||",
      code: "declare const x: string | null | undefined;\nif (x === undefined || x === null) {}",
      output: "declare const x: string | null | undefined;\nif (x == null) {}",
      errors: [error("x", "==")],
    },
    {
      name: "null then undefined with &&",
      code: "declare const x: string | null | undefined;\nif (x !== null && x !== undefined) {}",
      output: "declare const x: string | null | undefined;\nif (x != null) {}",
      errors: [error("x", "!=")],
    },
    {
      name: "undefined then null with &&",
      code: "declare const x: string | null | undefined;\nif (x !== undefined && x !== null) {}",
      output: "declare const x: string | null | undefined;\nif (x != null) {}",
      errors: [error("x", "!=")],
    },
    {
      name: "reversed yoda operands",
      code: "declare const x: string | null | undefined;\nif (null === x || undefined === x) {}",
      output: "declare const x: string | null | undefined;\nif (x == null) {}",
      errors: [error("x", "==")],
    },
    {
      name: "keeps preceding and following conditions in order",
      code: "declare const versionId: string;\ndeclare const n: number | null | undefined;\nif (!versionId || n === null || n === undefined || n === 0) {}",
      output: "declare const versionId: string;\ndeclare const n: number | null | undefined;\nif (!versionId || n == null || n === 0) {}",
      errors: [error("n", "==")],
    },
    {
      name: "keeps trailing && condition in order",
      code: "declare const a: string | null;\ndeclare const b: string | null | undefined;\nconst ok = a !== null && b !== null && b !== undefined;",
      output: "declare const a: string | null;\ndeclare const b: string | null | undefined;\nconst ok = a !== null && b != null;",
      errors: [error("b", "!=")],
    },
    {
      name: "multiple adjacent pairs in one chain",
      code: "declare const x: string | null | undefined;\ndeclare const y: string | null | undefined;\nif (x === null || x === undefined || y === null || y === undefined) {}",
      output: "declare const x: string | null | undefined;\ndeclare const y: string | null | undefined;\nif (x == null || y == null) {}",
      errors: [error("x", "=="), error("y", "==")],
    },
    {
      name: "repeated adjacent pairs on the same variable do not overlap",
      code: "declare const x: string | null | undefined;\nif (x === null || x === undefined || x === null || x === undefined) {}",
      output: "declare const x: string | null | undefined;\nif (x == null || x == null) {}",
      errors: [error("x", "=="), error("x", "==")],
    },
    {
      name: "parenthesized individual comparisons",
      code: "declare const x: string | null | undefined;\nif ((x === null) || (x === undefined)) {}",
      output: "declare const x: string | null | undefined;\nif (x == null) {}",
      errors: [error("x", "==")],
    },
    {
      name: "parenthesized identifier operand",
      code: "declare const x: string | null | undefined;\nif ((x) === null || x === (undefined)) {}",
      output: "declare const x: string | null | undefined;\nif (x == null) {}",
      errors: [error("x", "==")],
    },
    {
      name: "keyword directly before parenthesized comparison keeps space",
      code: "function isEmpty(x: string | null | undefined) { return(x === null) || x === undefined; }",
      output: "function isEmpty(x: string | null | undefined) { return x == null; }",
      errors: [error("x", "==")],
    },
    {
      name: "parenthesized pair inside larger chain",
      code: "declare const a: boolean;\ndeclare const x: string | null | undefined;\nconst ok = a || (x === null || x === undefined);",
      output: "declare const a: boolean;\ndeclare const x: string | null | undefined;\nconst ok = a || (x == null);",
      errors: [error("x", "==")],
    },
    {
      name: "cross-parenthesis chain reports without autofix",
      code: "declare const a: boolean;\ndeclare const x: string | null | undefined;\nconst ok = (a || x === null) || x === undefined;",
      output: null,
      errors: [error("x", "==")],
    },
    {
      name: "comment between comparisons reports without autofix",
      code: "declare const x: string | null | undefined;\nif (x === null /* absent */ || x === undefined) {}",
      output: null,
      errors: [error("x", "==")],
    },
    {
      name: "comment inside parenthesized comparison reports without autofix",
      code: "declare const x: string | null | undefined;\nif ((/* keep */ x === null) || x === undefined) {}",
      output: null,
      errors: [error("x", "==")],
    },
    {
      name: "undeclared global reports without autofix",
      code: "if (globalValue === null || globalValue === undefined) {}",
      output: null,
      errors: [error("globalValue", "==")],
    },
    {
      name: "shadowed undefined in sibling scope does not affect outer check",
      code: "function shadow(undefined: number) { return undefined; }\nexport function check(x: string | null | undefined) { return x === null || x === undefined; }",
      output: "function shadow(undefined: number) { return undefined; }\nexport function check(x: string | null | undefined) { return x == null; }",
      errors: [error("x", "==")],
    },
  ],
}));

ruleTester({ cwd: FIXTURES }).run("no-null-and-undefined-comparison (typed)", rule, typed({
  valid: [
    {
      name: "typed HTMLAllCollection returned from helper is skipped",
      code: "declare function getAll(): HTMLAllCollection | null | undefined;\nconst all = getAll();\nif (all === null || all === undefined) {}",
    },
    {
      name: "typed Readonly<HTMLAllCollection> is skipped",
      code: "declare function getAll(): Readonly<HTMLAllCollection> | null | undefined;\nconst all = getAll();\nif (all === null || all === undefined) {}",
    },
    {
      name: "typed Pick<HTMLAllCollection, 'length'> is skipped",
      code: "declare function getAll(): Pick<HTMLAllCollection, 'length'> | null | undefined;\nconst all = getAll();\nif (all === null || all === undefined) {}",
    },
    {
      name: "generic constrained to HTMLAllCollection is skipped",
      code: "export function check<T extends HTMLAllCollection | null | undefined>(all: T) { return all === null || all === undefined; }",
    },
    {
      name: "sub-interface extending HTMLAllCollection is skipped",
      code: "interface SubAll extends HTMLAllCollection { extra?: string }\nexport function check(all: SubAll | null | undefined) { return all === null || all === undefined; }",
    },
  ],
  invalid: [
    {
      name: "typed unknown parameter is reported and autofixed",
      code: "export const isPresent = (value: unknown) => value !== null && value !== undefined;",
      output: "export const isPresent = (value: unknown) => value != null;",
      errors: [error("value", "!=")],
    },
    {
      name: "typed string array with length property is still reported",
      code: "export function check(items: readonly string[] | null | undefined) { return items === null || items === undefined; }",
      output: "export function check(items: readonly string[] | null | undefined) { return items == null; }",
      errors: [error("items", "==")],
    },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-null-and-undefined-comparison"])).resolves.toBeGreaterThan(0);
});
