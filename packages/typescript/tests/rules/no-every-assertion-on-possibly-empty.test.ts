import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-every-assertion-on-possibly-empty.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const VITEST = 'import { expect, it } from "vitest";\n';
const NODE = 'import assert from "node:assert/strict";\nimport { test } from "node:test";\n';
const CLAIM = "expect(orders.every((order) => order.final)).toBe(true);";
const inTest = (body: string): string => `${VITEST}it("cancels", async () => { const orders = await cancelAll(); ${body} });`;
const inNodeTest = (body: string): string => `${NODE}test("cancels", async (t) => { const orders = await cancelAll(); ${body} });`;
const report = { messageId: "possiblyEmpty" as const };

ruleTester().run("no-every-assertion-on-possibly-empty", rule, withDefaults({ filename: "src/orders.test.ts" }, {
  valid: [
    { name: "the number is asserted", code: inTest(`expect(orders).toHaveLength(2); ${CLAIM}`) },
    { name: "the number is asserted afterwards", code: inTest(`${CLAIM} expect(orders.length).toBe(2);`) },
    { name: "an element is asserted", code: inTest(`expect(orders[0]).toBeDefined(); ${CLAIM}`) },
    { name: "a value computed from the list is asserted", code: inTest(`const ids = orders.map((order) => order.id); expect(ids).toEqual(["a"]); ${CLAIM}`) },
    { name: "some element is asserted", code: inTest(`expect(orders.some((order) => order.paid)).toBe(true); ${CLAIM}`) },
    { name: "the test waits for elements", code: inTest(`await until(() => orders.length > 0); ${CLAIM}`) },
    { name: "the test stops on an empty list", code: inTest(`if (isEmpty(orders)) throw new Error("none"); ${CLAIM}`) },
    { name: "the sliced list is counted", code: inTest("expect(orders).toHaveLength(4); expect(orders.slice(1).every((order) => order.final)).toBe(true);") },
    { name: "a list built from literal elements", code: inTest("const all = await Promise.all([first(), second()]); expect(all.every((order) => order.final)).toBe(true);") },
    { name: "a mapped constant", code: inTest("expect(ORDERS.map(cancel).every((order) => order.final)).toBe(true);") },
    { name: "a query that throws when it finds nothing", code: inTest('expect(screen.getAllByRole("radio").every((radio) => radio.disabled)).toBe(true);') },
    { name: "the mock's calls are counted", code: inTest("expect(send).toHaveBeenCalledTimes(2); expect(send.mock.calls.every(([order]) => order.final)).toBe(true);") },
    { name: "the row count is asserted", code: inNodeTest("const saved = await db.query(sql); assert.equal(saved.rowCount, 2); assert.ok(saved.rows.every((row) => row.jobs === 1));") },
    { name: "the outer test counts for its step", code: inNodeTest('assert.equal(orders.length, 2); await t.test("step", () => { assert.ok(orders.every((order) => order.final)); });') },
    { name: "a condition that rules something out", code: inTest('expect(orders.every((order) => order.id !== "draft")).toBe(true);') },
    { name: "a negated condition", code: inTest("expect(orders.every((order) => !order.draft)).toBe(true);") },
    { name: "a bound", code: inTest("expect(orders.every((order) => order.endMs <= limit)).toBe(true);") },
    { name: "an absent value", code: inTest("expect(orders.every((order) => order.error === undefined)).toBe(true);") },
    { name: "an alternative that rules something out", code: inTest('expect(orders.every((order) => !order.method || order.method === "GET")).toBe(true);') },
    { name: "the claim is expected to fail", code: inTest("expect(orders.every((order) => order.final)).toBe(false); expect(orders.every((order) => order.final)).not.toBe(true);") },
    { name: "a table of cases", code: `${VITEST}it.each([0, 2])("cancels %i", async (count) => { const orders = await cancelAll(count); ${CLAIM} });` },
    { name: "a helper outside a test", code: `${VITEST}export function check(orders: Order[]) { ${CLAIM} }` },
    { name: "a local expect", code: `import { it } from "vitest"; import { expect } from "./own.js"; it("x", async () => { const orders = await cancelAll(); ${CLAIM} });` },
    { name: "production code", filename: "src/orders.ts", code: "export const done = (orders: Order[]) => orders.every((order) => order.final);" },
  ],
  invalid: [
    { name: "a property of each element", code: inTest(CLAIM), errors: [{ ...report, data: { list: "orders" } }] },
    { name: "a value of each element", code: inTest('expect(orders.every((order) => order.status === "cancelled")).toStrictEqual(true);'), errors: [report] },
    { name: "a truthy matcher", code: inTest("expect(orders.every((order) => order.final)).toBeTruthy();"), errors: [report] },
    { name: "a block body", code: inTest("expect(orders.every((order) => { return order.final; })).toBe(true);"), errors: [report] },
    { name: "node assert.ok", code: inNodeTest("assert.ok(orders.every((order) => order.jobs === 1 && order.error === null));"), errors: [report] },
    { name: "a bare node assert", code: inNodeTest("assert(orders.every((order) => order.final));"), errors: [report] },
    { name: "a node equality", code: inNodeTest("assert.equal(orders.every((order) => order.final), true);"), errors: [report] },
    { name: "a list the code under test fills", code: inTest("const rooms = []; await open(rooms); expect(rooms.every((room) => room.closed)).toBe(true);"), errors: [report] },
    { name: "a filter that can match nothing", code: inTest('expect(ORDERS.filter(isOpen).every((order) => order.status === "open")).toBe(true);'), errors: [report] },
    { name: "checks that an empty list passes", code: inTest(`expect(orders).toBeDefined(); expect(orders).not.toContain(draft); ${CLAIM}`), errors: [report] },
    { name: "two claims do not prove each other", code: inTest(`${CLAIM} ${CLAIM}`), errors: [report, report] },
    { name: "an assertion on a sibling", code: inTest('expect(client.state.status).toBe("ready"); expect(client.state.messages.every(({ final }) => final)).toBe(true);'), errors: [report] },
    { name: "a copy of an unproven list", code: inTest("expect([...orders].every((order) => order.final)).toBe(true);"), errors: [report] },
    { name: "a global test function", code: `it("x", async () => { const orders = await cancelAll(); ${CLAIM} });`, errors: [report] },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-every-assertion-on-possibly-empty"])).resolves.toBeGreaterThan(0);
});
