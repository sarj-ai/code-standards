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
  ],
  invalid: [
    { code: "function list(items) { const values = []; for (const item of items) values.push(project(item)); return values; }", errors: [{ messageId: "useProjection" }] },
    { code: "function list(items) { const values = []; for (const item of items) { if (item.hidden) continue; values.push(project(item)); } return values; }", errors: [{ messageId: "useProjection" }] },
    { code: "function list(headers) { const keys = []; for (const [name] of headers) keys.push(name); return keys; }", errors: [{ messageId: "useProjection" }] },
  ],
});
