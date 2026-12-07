// vitest: shared-module-graph
import rule from "../../src/rules/require-each-title-placeholder.js";
import { ruleTester } from "./_tester.js";

const FILE = "parser.test.ts";
const VITEST = "import { describe, it as check } from 'vitest'; ";

ruleTester().run("require-each-title-placeholder", rule, {
  valid: [
    { name: "row field", filename: FILE, code: VITEST + "check.each([{name:'one'}, {name:'two'}])('parses $name', parse);" },
    { name: "formatted row index", filename: FILE, code: VITEST + "describe.for([[1], [2]])('case %#', check);" },
    { name: "small literal table", filename: FILE, code: VITEST + "check.each([[1]])('only format', parse);" },
    { name: "unproved runner", filename: FILE, code: "import { it } from 'custom-test'; it.each([1, 2])('x', parse);" },
  ],
  invalid: [
    { name: "literal title", filename: FILE, code: VITEST + "check.each([[1], [2]])('parses the input', parse);", errors: [{ messageId: "caseTitle" }] },
    { name: "literal percent is not a row placeholder", filename: FILE, code: VITEST + "check.concurrent.for([1, 2])('parses 100%%', parse);", errors: [{ messageId: "caseTitle" }] },
  ],
});
