// vitest: shared-module-graph
import { TIMESTAMP_ORDER_REQUIRES_TIEBREAKER_DOCUMENTATION } from "../../src/docs/timestamp-order-requires-tiebreaker.js";
import rule from "../../src/rules/timestamp-order-requires-tiebreaker.js";
import { ruleTester } from "./_tester.js";

const rules = ruleTester();
const prepare = (sql: string): string => `db.prepare(${JSON.stringify(sql)}).all();`;

rules.run("timestamp-order-requires-tiebreaker", rule, {
  valid: [
    TIMESTAMP_ORDER_REQUIRES_TIEBREAKER_DOCUMENTATION.examples[1].files[0].source,
    prepare("SELECT id FROM items ORDER BY created_at"),
    prepare("SELECT id FROM items ORDER BY created_at LIMIT -1"),
    prepare("SELECT DISTINCT id FROM items ORDER BY created_at LIMIT 10"),
    prepare("SELECT items.created_at AS stamp FROM items ORDER BY items.created_at DESC LIMIT 10"),
    prepare("SELECT id FROM items ORDER BY created_at FETCH FIRST 10 ROWS WITH TIES"),
    prepare("SELECT count(*) FROM items ORDER BY created_at LIMIT 10"),
    prepare("SELECT id FROM items ORDER BY created_at, coalesce(priority, id) LIMIT 10"),
    prepare("SELECT id FROM items ORDER BY \"created_at\" LIMIT 10"),
    prepare("SELECT id FROM items /* ORDER BY created_at LIMIT 10 */"),
    { code: prepare("SELECT id FROM items ORDER BY created_at LIMIT 10"), filename: "/repo/src/repo.test.ts" },
  ],
  invalid: [
    TIMESTAMP_ORDER_REQUIRES_TIEBREAKER_DOCUMENTATION.examples[0].files[0].source,
    prepare("SELECT id FROM items ORDER BY items.updated_at NULLS LAST LIMIT 10"),
    prepare("SELECT id FROM items ORDER BY created_at, random() LIMIT 10"),
    prepare("SELECT id FROM (SELECT id FROM items ORDER BY created_at LIMIT 10) AS first_page"),
    prepare("SELECT id FROM items WHERE score = coalesce(a, b) ORDER BY created_at DESC LIMIT 10"),
  ].map(code => ({ code, errors: [{ messageId: "unstable" }] })),
});
