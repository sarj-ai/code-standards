/** @fileoverview no-split-sql-writes — the documentation and executable examples of `@sarj/no-split-sql-writes`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SPLIT_SQL_WRITES_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Send SQL writes that belong together as one batch or transaction.",
  rationale:
    "Outside a transaction every SQL statement commits by itself. When the process stops, the request times out or the second statement fails, the first one stays: the old row is gone and the new one never came. Awaiting them one by one also costs a round trip for each statement.",
  remediation:
    "On Cloudflare D1, pass the prepared statements to `db.batch([...])`, which runs them as one transaction in one round trip. Elsewhere, run them in the driver's transaction. If a write may fail alone, give it its own `catch`.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Reports the second of two or more awaited writes in the same block, on the same database, when nothing between them awaits, leaves the block or uses an earlier result. Each of them may also be in an `if` of that block, but in the body of a loop only its plain writes are combined. Writes in helper functions, other loops and a `switch` are not combined.",
    "A branch or loop is accepted when it awaits anything else, such as an upload or `batch`, or has a `try`, `return`, `break` or `continue` of its own. An `if` counts as one write, so its two sides are accepted. Two `if` statements are accepted when their tests are `x` and `!x`, `a === b` and `a !== b`, or compare one value with different literals, also with `==` and `!=`, but not when they exclude each other in another way.",
    "A `for` or `for...of` is combined only with a `DELETE` directly before it, when all its writes insert into that same table. Other writes before or after a loop may be a lease, a heartbeat or saved progress, so an order with its lines in a loop, or a total after them, is not reported.",
    "One batch doesn't fit every fix. Split the rows of a large loop into chunks, and remember that D1 takes at most 100 bound parameters for each statement. For optional fields of one row, one `UPDATE` is better than a batch.",
    "`await Promise.all([...])` is reported when two of its elements write to the same database, because they still commit one by one. `Promise.allSettled` and `Promise.all(rows.map(...))` are accepted.",
    "A write is recognised by its SQL, written in place or in a constant of the same file, in `prepare(sql).run()`, a template tag, or `run`, `query`, `exec` and `execute` with the SQL as first argument. Query builders are not recognised.",
    "Except for D1's `prepare`, a database that is a parameter, or part of one, is accepted because the caller may have opened a transaction on it, also in `tx ?? pool`. This includes the parameters of a function that creates a store, but not a class field, unless its name or type is that of a transaction.",
    "A transaction is recognised by its name, its written type, the call that made it (`await client.transaction()`, `await pool.connect()`), `beginTransaction()`, `startTransaction()` or `commit()` on the same database, or a `BEGIN` that a function around the writes sends. A callback counts when it is written in the call of `transaction`, `begin`, `tx`, `withTx`, `atomic`, `runInTransactionWithRetry` and the like.",
    "Not recognised: a transaction passed as an option (`{ transaction: t }`), one opened by a decorator, and one that other methods of the class begin and commit. A client from `pool.connect()` is accepted even when nothing begins a transaction on it.",
    "A `DELETE` that prunes old rows, with `<`, `<=` or `NOT IN (SELECT … LIMIT …)`, is not counted as a write and ends a run. An insert that ignores an existing row, directly followed by an `UPDATE` of the same table, is accepted.",
    "Other writes that do not depend on each other are reported too: one batch still saves a round trip. Tests, generated files and paths with the word `init`, `seed` or `migrate` are skipped.",
  ],
  examples: [
    {
      id: "one-batch",
      title: "Send both writes in one batch",
      outcome: "no-match",
      files: [{
        path: "src/address-store.ts",
        source: 'export async function replaceAddress(db: D1Database, userId: string, city: string): Promise<void> {\n  await db.batch([\n    db.prepare("DELETE FROM addresses WHERE user_id = ?").bind(userId),\n    db.prepare("INSERT INTO addresses (user_id, city) VALUES (?, ?)").bind(userId, city),\n  ]);\n}\n',
      }],
      focusPath: "src/address-store.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "separate-commits",
      title: "Do not commit half of a change",
      outcome: "match",
      files: [{
        path: "src/address-store.ts",
        source: 'export async function replaceAddress(db: D1Database, userId: string, city: string): Promise<void> {\n  await db.prepare("DELETE FROM addresses WHERE user_id = ?").bind(userId).run();\n  await db.prepare("INSERT INTO addresses (user_id, city) VALUES (?, ?)").bind(userId, city).run();\n}\n',
      }],
      focusPath: "src/address-store.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "tagged-writes",
      scenarioId: "sql-tag",
      title: "Do not await related tagged writes one by one",
      outcome: "match",
      files: [{
        path: "src/close-account.ts",
        source: 'import { sql } from "./database.js";\n\nexport async function closeAccount(id: string): Promise<void> {\n  await sql`DELETE FROM sessions WHERE account_id = ${id}`;\n  await sql`UPDATE accounts SET closed = true WHERE id = ${id}`;\n}\n',
      }],
      focusPath: "src/close-account.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "tagged-transaction",
      scenarioId: "sql-tag",
      title: "Run tagged writes in one transaction",
      outcome: "no-match",
      files: [{
        path: "src/close-account.ts",
        source: 'import { sql } from "./database.js";\n\nexport async function closeAccount(id: string): Promise<void> {\n  await sql.begin(async (tx) => {\n    await tx`DELETE FROM sessions WHERE account_id = ${id}`;\n    await tx`UPDATE accounts SET closed = true WHERE id = ${id}`;\n  });\n}\n',
      }],
      focusPath: "src/close-account.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "replaced-list",
      scenarioId: "list-loop",
      title: "Do not clear a list and then insert its rows one by one",
      outcome: "match",
      files: [{
        path: "src/order-lines.ts",
        source: 'export async function replaceLines(db: D1Database, orderId: string, skus: readonly string[]): Promise<void> {\n  await db.prepare("DELETE FROM lines WHERE order_id = ?").bind(orderId).run();\n  for (const sku of skus) {\n    await db.prepare("INSERT INTO lines (order_id, sku) VALUES (?, ?)").bind(orderId, sku).run();\n  }\n}\n',
      }],
      focusPath: "src/order-lines.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "replaced-list-batch",
      scenarioId: "list-loop",
      title: "Clear the list and insert its rows in one batch",
      outcome: "no-match",
      files: [{
        path: "src/order-lines.ts",
        source: 'export async function replaceLines(db: D1Database, orderId: string, skus: readonly string[]): Promise<void> {\n  const insert = db.prepare("INSERT INTO lines (order_id, sku) VALUES (?, ?)");\n  await db.batch([\n    db.prepare("DELETE FROM lines WHERE order_id = ?").bind(orderId),\n    ...skus.map((sku) => insert.bind(orderId, sku)),\n  ]);\n}\n',
      }],
      focusPath: "src/order-lines.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
