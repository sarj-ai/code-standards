import rule from "../../src/rules/prefer-group-by.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-group-by", rule, {
  valid: [
    "function group(rows) { return Map.groupBy(rows, row => row.key); }",
    "function group(rows, groups) { for (const row of rows) { const key = row.key; const b = groups.get(key) ?? []; b.push(row); groups.set(key, b); } return groups; }",
    "function group(rows) { const groups = new Map(); for (const row of rows) { const key = row.key; const b = groups.get(key) ?? []; b.push(row.value); groups.set(key, b); } return groups; }",
    "function group(rows) { const groups = new Map(); for (const row of rows) { const key = row.key; const b = groups.get(key) ?? []; b.push(row); groups.set(key, b); groups.set('all', [row]); } return groups; }",
    "function group(rows, Map) { const groups = new Map(); for (const row of rows) { const key = row.key; const b = groups.get(key) ?? []; b.push(row); groups.set(key, b); } return groups; }",
    "function group(rows) { const groups = new Map(); for (const row of rows) { const row = makeOtherRow(); const key = row.key; const b = groups.get(key) ?? []; b.push(row); groups.set(key, b); } return groups; }",
    "function group(rows) { const groups = new Map(); for (const row of rows) { const key = row.key; observe(groups); const b = groups.get(key) ?? []; b.push(row); groups.set(key, b); } return groups; }",
  ],
  invalid: [
    {
      code: "function group(rows) { const groups = new Map(); for (const row of rows) { const key = row.key; const b = groups.get(key) ?? []; b.push(row); groups.set(key, b); } return groups; }",
      errors: [{ messageId: "group" }],
    },
    {
      code: "function group(rows) { const groups = new Map(); for (const row of rows) { if (row.hidden) continue; const key = row.key; const b = groups.get(key); if (b) b.push(row); else groups.set(key, [row]); } return groups; }",
      errors: [{ messageId: "group" }],
    },
  ],
});
