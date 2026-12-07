import rule from "../../src/rules/no-open-record-fixed-key-read.js";
import { ruleTester } from "./_tester.js";

const error = { messageId: "openRecord" } as const;

ruleTester().run("no-open-record-fixed-key-read", rule, {
  valid: [
    "function forward(row: Record<string, unknown>) { return encode(row); }",
    "function total(row: Record<string, unknown>, key: string) { return Object.entries(row).length + Number(row[key]) + Number(row.count) + Number(row.size); }",
    "function first(row: Record<string, unknown>) { row.updated = true; return row.name; }",
    "function label(row: Record<string, unknown>) { function format(row: { name: string; phone: string }) { return row.name + row.phone; } return row.name; }",
    "function label(row: Record<string, unknown>) { return [row.name, row['name']]; }",
    "function fresh(row: Record<string, unknown>) { row = data(); return [row.name, row.phone]; }",
    "type Record<Key, Value> = { name: string; phone: string }; function label(row: Record<string, unknown>) { return row.name + row.phone; }",
  ],
  invalid: [
    { code: "function label(row: Record<string, unknown>) { return String(row.name) + String(row['phone']); }", errors: [error] },
    { code: "function describe(row: { [key: string]: unknown }) { return 'name' in row && row['phone'] !== undefined; }", errors: [error] },
    { code: "function isRecord(value: unknown): value is Record<string, unknown> { return value !== null && Object(value) === value; } function label(row: unknown) { return isRecord(row) && String(row.name) + String(row.phone); }", errors: [error] },
  ],
});
