import rule from "../../src/rules/prefer-collection-projection.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-collection-projection", rule, {
  valid: [
    "function list(items) { return Array.from(items, project); }",
    "async function list(items) { const values = []; for (const item of items) values.push(await project(item)); return values; }",
    "function list(items) { const values = []; for (const item of items) values.push(...expand(item)); return values; }",
    "function list(items) { const values = []; for (const item of items) { if (values.length >= cap) break; values.push(project(item)); } return values; }",
    "function list(items) { const values = []; for (const item of items) values.push(project(item, values)); return values; }",
    "function list(items, existing) { const values = []; for (const item of items) existing.push(project(item)); return values; }",
    { name: "first-match returning transformed value", code: "function lookup(items) { for (const item of items) { if (item.ok) return item.id; } return null; }" },
    { name: "first-match over Map values iterator", code: "function lookup(map: Map<string, { ok: boolean }>) { for (const item of map.values()) { if (item.ok) return item; } return null; }" },
    { name: "boolean search over Set", code: "function check(items: Set<{ active: boolean }>) { let found = false; for (const item of items) { if (item.active) { found = true; break; } } return found; }" },
    { name: "boolean search visits holes in a sparse array", code: "function check() { let found = false; for (const item of [, true]) { if (item === undefined) { found = true; break; } } return found; }" },
    { name: "boolean search over a stable alias of a sparse array", code: "function check() { const values = [, true]; const alias = values; let found = false; for (const item of alias) { if (item === undefined) { found = true; break; } } return found; }" },
    { name: "boolean loop without break", code: "function check(items: { ok: boolean }[]) { let found = false; for (const item of items) { if (item.ok) { found = true; } } return found; }" },
    { name: "object builder with side read", code: "function build(record) { const out = {}; for (const [k, v] of Object.entries(record)) { out[k] = transform(v, out); } return out; }" },
    { name: "map builder with await", code: "async function build(items) { const out = new Map(); for (const item of items) { out.set(item.id, await load(item)); } return out; }" },
  ],
  invalid: [
    { code: "function list(items) { const values = []; for (const item of items) values.push(project(item)); return values; }", errors: [{ messageId: "useProjection" }] },
    { code: "function list(items) { const values = []; for (const item of items) { if (item.hidden) continue; values.push(project(item)); } return values; }", errors: [{ messageId: "useProjection" }] },
    { code: "function list(headers) { const keys = []; for (const [name] of headers) keys.push(name); return keys; }", errors: [{ messageId: "useProjection" }] },
    { name: "first-match search returning null", code: "function findActive(items: readonly { active: boolean }[]) { for (const item of items) { if (item.active) return item; } return null; }", errors: [{ messageId: "useFind" }] },
    { name: "first-match search returning undefined", code: "function findActive(items: { active: boolean }[]) { for (const item of items) { if (item.active) { return item; } } return undefined; }", errors: [{ messageId: "useFind" }] },
    { name: "boolean search loop", code: "function hasActive(items: readonly { active: boolean }[]) { let found = false; for (const item of items) { if (item.active) { found = true; break; } } return found; }", errors: [{ messageId: "useSome" }] },
    { name: "boolean search visits explicitly stored undefined", code: "function check() { let found = false; for (const item of [undefined, true]) { if (item === undefined) { found = true; break; } } return found; }", errors: [{ messageId: "useSome" }] },
    { name: "boolean search after filling a hole", code: "function check() { const values = [, true]; values[0] = false; let found = false; for (const item of values) { if (item) { found = true; break; } } return found; }", errors: [{ messageId: "useSome" }] },
    { name: "first-match search can visit holes", code: "function lookup() { for (const item of [, true]) { if (item) return item; } return null; }", errors: [{ messageId: "useFind" }] },
    { name: "Object.fromEntries builder loop", code: "function clean(record) { const out = {}; for (const [k, v] of Object.entries(record)) { if (!v) continue; out[k] = v.trim(); } return out; }", errors: [{ messageId: "useFromEntries" }] },
    { name: "Map constructor builder loop", code: "function index(items) { const byId = new Map(); for (const item of items) { byId.set(item.id, item); } return byId; }", errors: [{ messageId: "useMapConstructor" }] },
  ],
});
