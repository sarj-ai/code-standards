/** @fileoverview require-pg-client-error-listener — the documentation and executable examples of `@sarj/require-pg-client-error-listener`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_PG_CLIENT_ERROR_LISTENER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Listen for errors on standalone node-postgres clients and on clients that a pool hands out.",
  rationale:
    "A `pg` pool removes its own listener while a client is checked out, and a standalone `new Client()` has no default `error` listener at all. If the server restarts or the connection drops in that time, the client emits `error` with no listener and Node.js ends the process, even when the running query is in a `try` block. `pool.query()` is not affected.",
  remediation:
    "For a pool, add a listener to each client in `pool.on(\"acquire\", …)` and remove it in `pool.on(\"release\", …)`. For a standalone `Client`, call `client.on(\"error\", …)` before `client.connect()`. The running query still rejects, so the listener only has to log.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "A pool or standalone client is reported when the same file makes it with `new Pool()` or `new Client()` from `pg` and calls `connect()` on it. The receiver must be the variable or field that holds the instance, or have the written type `Pool` or `Client`. Files that only receive an instance or load `pg` with `require()` are not checked, nor are query builders that check out clients themselves.",
    "For a pool, an `error` listener on anything but a known pool or standalone client counts as handled, and so does passing the pool to a function, or its clients to one from `connect`, `acquire` or `onConnect`. For a standalone client, calling `on(\"error\", …)` or `addListener(\"error\", …)` on it or passing it to a function counts as handled. Those functions are not read.",
    "A client that is closed or released at once, with no query in between, is reported although nothing can fail in that time.",
  ],
  references: ["https://node-postgres.com/apis/pool#events", "https://node-postgres.com/apis/client#events"],
  examples: [
    {
      id: "idle-clients-only",
      scenarioId: "pool-client",
      title: "Do not rely on the pool's own error event",
      outcome: "match",
      files: [{
        path: "src/database.ts",
        source: `import { Pool } from "pg";

const pool = new Pool();
pool.on("error", (error) => console.error(error.message));

export async function readInTransaction() {
  const client = await pool.connect();
  try {
    await client.query("BEGIN READ ONLY");
  } finally {
    client.release(true);
  }
}
`,
      }],
      focusPath: "src/database.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "checked-out-clients",
      scenarioId: "pool-client",
      title: "Listen on each client while it is checked out",
      outcome: "no-match",
      files: [{
        path: "src/database.ts",
        source: `import { Pool } from "pg";

const logError = (error: Error) => console.error(error.message);
const pool = new Pool();
pool.on("error", logError);
pool.on("acquire", (client) => client.on("error", logError));
pool.on("release", (_error, client) => client.off("error", logError));

export async function readInTransaction() {
  const client = await pool.connect();
  try {
    await client.query("BEGIN READ ONLY");
  } finally {
    client.release(true);
  }
}
`,
      }],
      focusPath: "src/database.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "standalone-client-no-listener",
      scenarioId: "standalone-client",
      title: "Do not connect a standalone Client without an error listener",
      outcome: "match",
      files: [{
        path: "src/migrate.ts",
        source: `import { Client } from "pg";

export async function openMigrationClient(connectionString: string) {
  const client = new Client({ connectionString });
  await client.connect();
  return client;
}
`,
      }],
      focusPath: "src/migrate.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "standalone-client-with-listener",
      scenarioId: "standalone-client",
      title: "Attach an error listener before connecting a standalone Client",
      outcome: "no-match",
      files: [{
        path: "src/migrate.ts",
        source: `import { Client } from "pg";

export async function openMigrationClient(connectionString: string) {
  const client = new Client({ connectionString });
  client.on("error", (error) => console.error(error.message));
  await client.connect();
  return client;
}
`,
      }],
      focusPath: "src/migrate.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
