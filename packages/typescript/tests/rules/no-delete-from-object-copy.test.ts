import rule from "../../src/rules/no-delete-from-object-copy.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-delete-from-object-copy", rule, {
  valid: [
    "function sanitize(input) { const { id: _id, ...copy } = { ...input }; return copy; }",
    "function maintain(input, cache) { const copy = { ...input }; delete cache.id; return copy; }",
    "function maintain(input) { const copy = { ...input }; publish(copy); delete copy.id; }",
    "function maintain(input, key) { const copy = { ...input }; delete copy[key]; }",
    "function maintain(input) { const copy = { ...input, invalid: true }; delete copy.invalid; }",
    "function reset(node) { delete node.dataset.status; }",
    { filename: "src/generated/scenario.ts", code: "function sanitize(input) { const copy = { ...input }; delete copy.id; }" },
  ],
  invalid: [
    { code: "function sanitize(input) { const copy = { ...input }; delete copy.id; return copy; }", errors: [{ messageId: "omit" }] },
    { code: "function sanitize(input) { const copy = { ...input }; delete copy['id']; return copy; }", errors: [{ messageId: "omit" }] },
  ],
});
