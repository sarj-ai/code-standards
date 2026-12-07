// vitest: shared-module-graph
import rule from "../../src/rules/repeated-test-composition.js";
import { ruleTester } from "./_tester.js";

const FILE = "checkout.test.ts";
const HEAD = "import { describe, it } from 'vitest'; import { Checkout } from './checkout'; ";
const FIRST = "it('quotes', () => { const checkout = new Checkout(store, clock); quote(checkout); }); ";
const SECOND = "it('charges', () => { const checkout = new Checkout(store, clock); charge(checkout); }); ";
const THIRD = "it('refunds', () => { const checkout = new Checkout(store, clock); refund(checkout); }); ";

ruleTester().run("repeated-test-composition", rule, {
  valid: [
    { name: "two siblings do not meet the threshold", filename: FILE, code: HEAD + "describe('checkout', () => { " + FIRST + SECOND + "});" },
    { name: "one case depends on a different clock", filename: FILE, code: HEAD + "describe('checkout', () => { " + FIRST + SECOND + THIRD.replace("clock", "utcClock") + "});" },
    { name: "cases in distinct suites", filename: FILE, code: HEAD + "describe('ordering', () => { " + FIRST + SECOND + "}); describe('refunding', () => { " + THIRD + "});" },
  ],
  invalid: [
    { name: "three sibling constructors", filename: FILE, code: HEAD + "describe('checkout', () => { " + FIRST + SECOND + THIRD + "});", errors: [{ messageId: "repeatedComposition" }] },
  ],
});
