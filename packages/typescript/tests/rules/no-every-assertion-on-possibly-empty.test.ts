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
const LOOP = 'for (const order of orders) expect(order.status).toBe("cancelled");';
const emptyLoop = { messageId: "emptyLoop" as const };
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
    { name: "a loop over a counted list", code: inTest(`expect(orders).toHaveLength(2); ${LOOP}`) },
    { name: "a loop over a list compared with another", code: inTest(`expect(await listAll()).toEqual(orders.map((order) => order.id)); ${LOOP}`) },
    { name: "a loop over a local literal", code: inTest('const states = ["open", "done"] as const; for (const state of states) expect(screen.getByText(state)).toBeVisible();') },
    { name: "a loop over either of two literals", code: inTest('const keys = mac ? ["Meta+Z"] : ["Control+Z", "Control+Y"]; for (const key of keys) expect(press(key)).toBe(true);') },
    { name: "a loop over what a local helper always returns", code: `${VITEST}const reads = () => [vi.fn(), vi.fn()]; it("x", () => { for (const read of reads()) expect(read).toHaveBeenCalledOnce(); });` },
    { name: "a loop over a member of a constant", code: inTest('for (const flow of FLOWS.branches) expect(flow.kind).toBe("flow");') },
    { name: "a loop over a set of literals", code: inTest('for (const name of new Set(["a", "b"])) expect(read(name)).toBe("x");') },
    { name: "a loop over counted lists put together", code: inTest('const more = await cancelAll(); expect(more).toHaveLength(1); for (const order of [...orders, ...more]) expect(order.status).toBe("cancelled");') },
    { name: "a loop over a list the test fills", code: inTest('user.orders = Array.from({ length: 9 }, create); for (const order of user.orders) expect(render(order)).toBe("x");') },
    { name: "a loop over counted Playwright locators", code: inTest('const rows = page.locator("tr"); await expect(rows).toHaveCount(2); for (const row of await rows.all()) await expect(row).toHaveText("x");') },
    { name: "a loop that counts what it checked", code: inTest('let checked = 0; for (const order of orders) { expect(order.status).toBe("cancelled"); checked += 1; } expect(checked).toBe(2);') },
    { name: "a loop that collects what it checked", code: inTest('const ids = []; for (const order of orders) { expect(order.status).toBe("cancelled"); ids.push(order.id); } expect(ids).toEqual(["a"]);') },
    { name: "a loop that only rules something out", code: inTest("for (const order of orders) { expect(order.status).not.toBe(\"draft\"); expect(order.error).toBeUndefined(); expect(order.ms).toBeLessThan(9); expect(order.ms).toBeGreaterThan(1); expect(order.id).toBeDefined(); expect(order.draft).toBeFalsy(); expect(order.next).toBeNull(); expect(row(order)).toBeHidden(); expect(problems(order)).toEqual([]); expect(order.errors).toHaveLength(0); expect(order.id !== 'x').toBe(true); expect(order.next).toBe(null); expect(order.draft).toBe(false); }") },
    { name: "a node loop that only rules something out", code: inNodeTest('for (const order of orders) { assert.notEqual(order.status, "draft"); assert.ok(!order.draft); assert.equal(order.error, null); assert.doesNotMatch(order.id, /x/u); assert.ifError(order.error); }') },
    { name: "a loop over a string", code: inTest('for (const letter of "ABC") expect(read(letter)).toBe("x");') },
    { name: "a loop over split text", code: inTest('for (const word of text.split(" ")) expect(read(word)).toBe("x");') },
    { name: "a loop over a literal with more added", code: inTest('for (const name of ["a"].concat(more)) expect(read(name)).toBe("x");') },
    { name: "a loop over a map of literals", code: inTest('for (const [name] of new Map([["a", 1]])) expect(read(name)).toBe("x");') },
    { name: "a loop over a list the test pushes to", code: inTest('const users = []; users.push(await create()); for (const user of users) expect(user.status).toBe("new");') },
    { name: "a loop after the list is shown not to be empty", code: inTest(`expect(orders).not.toHaveLength(0); ${LOOP}`) },
    { name: "a test that must assert something", code: inTest(`expect.hasAssertions(); ${LOOP}`) },
    { name: "a loop that counts with an assignment", code: inTest('let checked = 0; for (const order of orders) { expect(order.status).toBe("cancelled"); checked++; } expect(checked).toBe(2);') },
    { name: "a loop over what a longer helper returns", code: `${VITEST}function reads() { const first = vi.fn(); return [first, vi.fn()]; } it("x", () => { for (const read of reads()) expect(read).toHaveBeenCalledOnce(); });` },
    { name: "a property with the name of the element", code: inTest("for (const status of orders) { await send(); expect(response.status).toBe(200); }") },
    { name: "a suite over a table of cases", code: `${VITEST}describe.each([0, 2])("%i", (count) => { it("x", async () => { const orders = await cancelAll(count); ${LOOP} }); });` },
    { name: "a test for each item of a loop", code: `${VITEST}for (const shop of SHOPS) it(shop.name, () => { for (const order of shop.orders) expect(order.status).toBe("cancelled"); });` },
    { name: "a loop over expected values", code: inTest("for (const order of orders) expect(text).toContain(order.title);") },
    { name: "a loop that only acts", code: inTest("for (const order of orders) await cancel(order); expect(cancel).toHaveBeenCalledTimes(2);") },
    { name: "an assertion in a callback the loop passes on", code: inTest('for (const order of orders) onDone(() => { expect(order.status).toBe("cancelled"); });') },
    { name: "a loop over a stream", code: inTest('for await (const order of orders) expect(order.status).toBe("cancelled");') },
    { name: "a loop over a table of cases", code: `${VITEST}it.each([0, 2])("cancels %i", async (count) => { const orders = await cancelAll(count); ${LOOP} });` },
    { name: "a loop that defines tests", code: `${VITEST}for (const order of load()) it(order.name, () => { expect(order.status).toBe("cancelled"); });` },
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
    { name: "a loop over the result", code: inTest(LOOP), errors: [{ ...emptyLoop, data: { list: "orders" } }] },
    { name: "a loop over a value computed from each element", code: inTest('for (const order of orders) { const row = render(order); await expect(row.find("td")).resolves.toHaveLength(3); }'), errors: [emptyLoop] },
    { name: "a loop over destructured entries", code: inTest('for (const [index, { status }] of orders.entries()) { if (index > 0) expect(status).toBe("cancelled"); }'), errors: [emptyLoop] },
    { name: "a loop over mock calls", code: inTest('for (const [order] of send.mock.calls) expect(order.status).toBe("cancelled");'), errors: [emptyLoop] },
    { name: "a node loop", code: inNodeTest('for (const order of orders) assert.equal(order.status, "cancelled");'), errors: [emptyLoop] },
    { name: "a node loop with a bare assertion", code: inNodeTest("for (const order of orders) assert.ok(order.final);"), errors: [emptyLoop] },
    { name: "only the outermost of nested loops", code: inTest("for (const order of orders) for (const line of order.lines) expect(line.paid).toBe(true);"), errors: [emptyLoop] },
    { name: "a loop over a filter that can match nothing", code: inTest('for (const order of ORDERS.filter(isOpen)) expect(order.status).toBe("open");'), errors: [emptyLoop] },
    { name: "a loop over what a recursive helper returns", code: `${VITEST}const open = (order) => order.next ? open(order.next) : []; it("x", () => { for (const order of open(load())) expect(order.final).toBeTruthy(); });`, errors: [emptyLoop] },
    { name: "a loop over what only one branch of a helper fills", code: `${VITEST}function open(all) { if (all) return ["a"]; return rest(); } it("x", () => { for (const name of open(load())) expect(read(name)).toBe("x"); });`, errors: [emptyLoop] },
    { name: "a loop over a list a callback pushes to", code: inTest('const sent = []; await run((order) => { sent.push(order); }); for (const order of sent) expect(order.status).toBe("cancelled");'), errors: [emptyLoop] },
    { name: "a loop over a member of something created in the file", code: inTest('const API = create(); for (const call of API.calls) expect(call.status).toBe("ok");'), errors: [emptyLoop] },
    { name: "a list assigned from a call", code: inTest(`user.orders = await cancelAll(); for (const order of user.orders) expect(order.status).toBe("cancelled");`), errors: [emptyLoop] },
    { name: "a list compared with nothing", code: inTest(`expect(orders).toEqual([]); ${LOOP}`), errors: [emptyLoop] },
    { name: "a loop that reads the list itself", code: inTest("for (const [index, order] of orders.entries()) expect(order.next).toBe(orders[index + 1]);"), errors: [emptyLoop] },
    { name: "two loops do not prove each other", code: inTest(`${LOOP} ${LOOP}`), errors: [emptyLoop, emptyLoop] },
    { name: "a loop and a claim do not prove each other", code: inTest(`${LOOP} ${CLAIM}`), errors: [emptyLoop, report] },
    { name: "a loop over a conditional list that can be empty", code: inTest('for (const key of mac ? ["Meta+Z"] : []) expect(press(key)).toBe(true);'), errors: [emptyLoop] },
    { name: "a global test function", code: `it("x", async () => { const orders = await cancelAll(); ${CLAIM} });`, errors: [report] },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-every-assertion-on-possibly-empty"])).resolves.toBeGreaterThan(0);
});
