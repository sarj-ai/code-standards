/** @fileoverview require-pg-client-error-listener — the documentation and executable examples of `@sarj/require-pg-client-error-listener`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_PG_CLIENT_ERROR_LISTENER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Listen for errors on the clients that a node-postgres pool hands out.",
  rationale:
    "The pool removes its own listener while a client is checked out. If the server restarts or the connection drops in that time, the client emits `error` with no listener and Node.js ends the process, also when the running query is in a `try` block. `pool.query()` is not affected.",
  remediation:
    "Add a listener to each client in `pool.on(\"acquire\", …)` and remove it in `pool.on(\"release\", …)`. The running query still rejects, so the listener only has to log.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "A pool is reported when the same file makes it with `new Pool()` from `pg` and calls `connect()` on it. The receiver must be the variable or field that holds the pool, or have the written type `Pool`. Files that only receive a pool or load `pg` with `require()` are not checked, nor are query builders that check out clients themselves.",
    "An `error` listener on anything but the pool counts as handled, and so does passing the pool to a function, or its clients to one from `connect`, `acquire` or `onConnect`. Those functions may add the listener and are not read.",
    "A client that is released at once, with no query in between, is reported although nothing can fail in that time.",
    "A single `new Client()` has the same problem and is not checked.",
  ],
  references: ["https://node-postgres.com/apis/pool#events", "https://node-postgres.com/apis/client#events"],
  examples: [
    {
      id: "idle-clients-only",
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
  ],
} as const satisfies RuleDocumentation;
