// vitest: shared-module-graph
import rule from "../../src/rules/no-raw-sql-in-tests.js";
import { ruleTester } from "./_tester.js";

const FILE = "leases.test.ts";
const PREPARE = "import { env as bindings } from 'cloudflare:workers'; const db = bindings.LEASE_DB; await db.prepare('SELECT key FROM leases').all();";

ruleTester().run("no-raw-sql-in-tests", rule, {
  valid: [
    { name: "migration replay", filename: "tests/migrations/leases.test.ts", code: PREPARE },
    { name: "shared state seeder", filename: "tests/test-support/leases.ts", code: PREPARE },
    { name: "unproved receiver", filename: FILE, code: "builder.prepare('SELECT key FROM leases');" },
    { name: "deliberately corrupts stored fixture state", filename: FILE, code: "import { env } from 'cloudflare:workers'; await env.LEASE_DB.prepare('UPDATE leases SET key = NULL').run();" },
    { name: "application boundary", filename: FILE, code: "expect(await store.list()).toHaveLength(1);" },
  ],
  invalid: [
    { name: "D1 connection alias", filename: FILE, code: PREPARE, errors: [{ messageId: "rawSql" }] },
    { name: "local SQLite database", filename: FILE, code: "import { DatabaseSync as SQLite } from 'node:sqlite'; const db = new SQLite(':memory:'); db.prepare('SELECT key FROM leases').all();", errors: [{ messageId: "rawSql" }] },
  ],
});
