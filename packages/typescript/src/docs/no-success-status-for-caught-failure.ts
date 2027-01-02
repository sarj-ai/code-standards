/** @fileoverview no-success-status-for-caught-failure — the documentation and executable examples of `@sarj/no-success-status-for-caught-failure`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SUCCESS_STATUS_FOR_CAUGHT_FAILURE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Answer with an error status when the work of a request throws.",
  rationale:
    "A response without a status is sent with 200. When the database is down, a caller that checks `response.ok` shows an empty list or a finished payment, and access logs, uptime checks and alerts count every failed request as a success.",
  remediation: "Pass 500, or 503 when a retry can help, and 400 when the `try` only reads the request. Make sure that the caller reads the body of an error response if it shows the reason.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Checks an answer returned directly in the block of a `catch`. An answer in an `if`, `switch` or conditional expression, in a variable, in `.catch(() => ...)` or after the `try` is not checked. A `catch` that contains a `throw` is skipped, and so is a Hono handler that calls `c.status(...)`. A helper that throws unknown errors again is not recognized.",
    "The answer is `NextResponse.json`, `Response.json` or Hono's `c.json` with an object literal that holds `ok: false`, `success: false` or a non-empty `error`. JSON-RPC answers are skipped, and so are fallback data without such a field and a local helper that builds the response.",
    "An endpoint that tests something for the caller, such as a connection or an address, may correctly answer 200 with `ok: false`. Disable the rule there.",
    "Skips files with the name `agent`, `mcp`, `tool`, `voice` or `webhook`, in singular or plural, and files below such a folder. A voice agent or a webhook sender may need status 200 to read the body or to stop retrying. Disable the rule in such a route elsewhere.",
  ],
  examples: [
    {
      id: "failed-read-503",
      scenarioId: "failed-read",
      title: "A failed database read gets status 503",
      outcome: "no-match",
      files: [{
        path: "src/orders.ts",
        source: `import { Hono } from "hono";
import { listOrders } from "./store.js";

export const orders = new Hono<{ Bindings: Env }>();

orders.get("/", async (c) => {
  try {
    return c.json({ ok: true, orders: await listOrders(c.env.DB) });
  } catch (error) {
    console.error("Could not list orders", error);
    return c.json({ ok: false, error: "unavailable" }, 503);
  }
});`,
      }],
      focusPath: "src/orders.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "failed-read-200",
      scenarioId: "failed-read",
      title: "A failed database read gets status 200",
      outcome: "match",
      files: [{
        path: "src/orders.ts",
        source: `import { Hono } from "hono";
import { listOrders } from "./store.js";

export const orders = new Hono<{ Bindings: Env }>();

orders.get("/", async (c) => {
  try {
    return c.json({ ok: true, orders: await listOrders(c.env.DB) });
  } catch (error) {
    console.error("Could not list orders", error);
    return c.json({ ok: false, error: "unavailable" });
  }
});`,
      }],
      focusPath: "src/orders.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
