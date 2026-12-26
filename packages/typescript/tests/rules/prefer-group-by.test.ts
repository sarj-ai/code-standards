import rule from "../../src/rules/prefer-group-by.js";
import { ruleTester } from "./_tester.js";

const grouping = (body: string) => `function group(rows) { const groups = new Map(); for (const row of rows) { ${body} } return groups; }`;

ruleTester().run("prefer-group-by", rule, {
  valid: [
    "function group(rows) { return Map.groupBy(rows, row => row.key); }",
    "function group(rows, groups) { for (const row of rows) { const key = row.key; const b = groups.get(key) ?? []; b.push(row); groups.set(key, b); } return groups; }",
    "function group(rows) { const groups = new Map(); for (const row of rows) { const key = row.key; const b = groups.get(key) ?? []; b.push(row.value); groups.set(key, b); } return groups; }",
    "function group(rows) { const groups = new Map(); for (const row of rows) { const key = row.key; const b = groups.get(key) ?? []; b.push(row); groups.set(key, b); groups.set('all', [row]); } return groups; }",
    "function group(rows, Map) { const groups = new Map(); for (const row of rows) { const key = row.key; const b = groups.get(key) ?? []; b.push(row); groups.set(key, b); } return groups; }",
    "function group(rows) { const groups = new Map(); for (const row of rows) { const row = makeOtherRow(); const key = row.key; const b = groups.get(key) ?? []; b.push(row); groups.set(key, b); } return groups; }",
    "function group(rows) { const groups = new Map(); for (const row of rows) { const key = row.key; observe(groups); const b = groups.get(key) ?? []; b.push(row); groups.set(key, b); } return groups; }",
    "function group(rows) { const groups = new Map<string, [Row, ...Row[]]>(); for (const row of rows) { const key = row.key; const b = groups.get(key); if (b === undefined) groups.set(key, [row]); else b.push(row); } return groups; }",
    grouping("const b = groups.get(row.key) ?? []; b.push(row); groups.set(row.other, b);"),
    grouping("if (row.key === null) continue; const b = groups.get(row.key) ?? []; b.push(row); groups.set(row.key, b);"),
    grouping("if (row.owner === null) continue; const key = row.owner; const b = groups.get(key) ?? []; b.push(row); groups.set(key, b);"),
    grouping("if (row.owner === null) continue; const b = groups.get(row.owner.id) ?? []; b.push(row); groups.set(row.owner.id, b);"),
    grouping("if (row.owner === null) continue; const key = row.owner.id; const b = groups.get(key) ?? []; b.push(row); groups.set(key, b);"),
    grouping("if (row.date === null) continue; const key = row.date.slice(0, 10); const b = groups.get(key) ?? []; b.push(row); groups.set(key, b);"),
    grouping("if (row.owner === null) continue; const key = keyOf(row.owner); const b = groups.get(key) ?? []; b.push(row); groups.set(key, b);"),
    grouping("if (!row.key) continue; const key = row.key; const b = groups.get(key) ?? []; b.push(row); groups.set(key, b);"),
    grouping("const key = await hash(row); const b = groups.get(key) ?? []; b.push(row); groups.set(key, b);").replace("function", "async function"),
    grouping("const b = groups.get(keyOf(row)) ?? []; b.push(row); groups.set(keyOf(row), b);"),
    grouping("const b = groups.get(row[field]) ?? []; b.push(row); groups.set(row[field], b);"),
    grouping("const b = groups.get(config.key) ?? []; b.push(row); groups.set(config.key, b);"),
    grouping("const key = row.key; const b = groups.get(key); if (b === undefined) b.push(row); else groups.set(key, [row]);"),
    grouping("const key = row.key; const b = groups.get(key); if (b !== undefined) groups.set(key, [row]); else b.push(row);"),
    grouping("const key = row.key; const b = groups.get(key); if (b === row) groups.set(key, [row]); else b.push(row);"),
    grouping("const key = row.key; const b = groups.get(key); if (limit === undefined) groups.set(key, [row]); else b.push(row);"),
    grouping("const key = row.key; const b = groups.get(key); if (-b) groups.set(key, [row]); else b.push(row);"),
    grouping("const key = row.key; const b = groups.get(key); if (!limit) groups.set(key, [row]); else b.push(row);"),
    grouping("const key = row.key; const b = groups.get(key); if (b < undefined) groups.set(key, [row]); else b.push(row);"),
  ],
  invalid: [
    ...[
      "const b = groups.get(row.key) ?? []; b.push(row); groups.set(row.key, b);",
      "if (row.ownerId === null) continue; const b = groups.get(row.owner.id) ?? []; b.push(row); groups.set(row.owner.id, b);",
      "const b = groups.get(row.owner.id); if (!b) groups.set(row.owner.id, [row]); else b.push(row);",
      "const key = row.key; const b = groups.get(key); if (b === undefined) groups.set(key, [row]); else b.push(row);",
      "const key = row.key; const b = groups.get(key); if (b == undefined) { groups.set(key, [row]); } else { b.push(row); }",
      "const key = row.key; const b = groups.get(key); if (b !== undefined) b.push(row); else groups.set(key, [row]);",
    ].map((body) => ({ code: grouping(body), errors: [{ messageId: "group" }] })),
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
