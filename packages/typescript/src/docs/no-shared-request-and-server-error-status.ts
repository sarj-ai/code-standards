/** @fileoverview no-shared-request-and-server-error-status — the documentation and executable examples of `@sarj/no-shared-request-and-server-error-status`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SHARED_REQUEST_AND_SERVER_ERROR_STATUS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Answer a broken request body and a server failure with different statuses.",
  rationale:
    "`await c.req.json()` and `await request.json()` throw when the client sends broken JSON. In one `try` with the database call, the `catch` can no longer tell the two apart. If it answers 500, a client mistake raises server alerts and may be retried. If it answers 400, an outage looks like a client mistake: nobody is alerted, and callers that retry only server errors give up. The same happens without a body, when the `catch` of a `GET` handler answers every failure with 400 or 404.",
  remediation:
    "Handle the body first: `const body = Schema.safeParse(await c.req.json().catch(() => undefined))`, and answer 400 when it fails. Keep the `try` for the work after it and answer 500 there. If that work also refuses requests, throw a named error class and answer 4xx only for `instanceof` that class. Check what callers do with the status before you change a webhook.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "A body read means `json()`, `formData()` or `parseBody()` from a Hono context or from a parameter typed `Request` or `NextRequest`. `text()` followed by `JSON.parse` and a cloned request are not followed.",
    "Reports only a `catch` in which every path returns a fixed status, all below 500 or all from 500. `isMissing ? 404 : 400` counts as both statuses. It is silent when the `catch` throws, goes on, computes the status, or separates only `ZodError` and answers 500 for the rest, although broken JSON then still gets 500.",
    "A 5xx status is reported even when the body read is the only work in the `try`.",
    "A 4xx status is reported only when the `try` also awaits a tagged query, or a call that gets a binding of the Worker as an argument or is made on one: `c.env`, `c.env.DB`, `this.env`, the `env` parameter, or a constant such as `drizzle(c.env.DB)`. Other calls are not reported, because they may validate the request.",
    "Without a body read in the `try`, a 4xx status is reported only when the last answer of the `catch` is 400, 404 or 422. Statuses such as 401 and 409 often answer any failure on purpose. Calls named like a validator, such as `verifyLink`, and calls that get the whole request or context are not reported then.",
    "A binding can itself refuse bad input, for example an unknown Workflow id. Such a call is reported too. So is a `catch` that leaves unknown errors to a helper that throws, because only a literal `throw` is recognized.",
    "Bindings named like a setting, such as `JWT_SECRET` or `DATABASE_URL`, don't count, so calls on a client made from a connection string are not followed. Its tagged queries are. Calls inside `Promise.all` or another wrapper are not followed for a 4xx status either.",
    "A reported call may refuse the request on purpose, for example for a duplicate name. Its other failures still get the same status.",
  ],
  references: [
    "https://hono.dev/docs/api/request",
    "https://developer.mozilla.org/en-US/docs/Web/API/Request/json",
    "https://www.rfc-editor.org/rfc/rfc9110#section-15.5",
  ],
  examples: [
    {
      id: "separate-statuses",
      scenarioId: "save-order",
      title: "Answer 400 for the body and 500 for the database",
      outcome: "no-match",
      files: [{
        path: "src/app.ts",
        source: `import { Hono } from "hono";
import { z } from "zod";

import { saveOrder } from "./save-order";

const app = new Hono<{ Bindings: { DB: D1Database } }>();
const OrderSchema = z.object({ id: z.string() });

app.post("/orders", async (c) => {
  const order = OrderSchema.safeParse(await c.req.json().catch(() => undefined));
  if (!order.success) return c.json({ error: "Invalid order" }, 400);
  try {
    await saveOrder(c.env.DB, order.data);
    return c.json({ saved: true });
  } catch (error) {
    console.error(error);
    return c.json({ error: "Could not save the order" }, 500);
  }
});`,
      }],
      focusPath: "src/app.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "one-status",
      scenarioId: "save-order",
      title: "A database outage is answered as an invalid order",
      outcome: "match",
      files: [{
        path: "src/app.ts",
        source: `import { Hono } from "hono";
import { z } from "zod";

import { saveOrder } from "./save-order";

const app = new Hono<{ Bindings: { DB: D1Database } }>();
const OrderSchema = z.object({ id: z.string() });

app.post("/orders", async (c) => {
  try {
    const order = OrderSchema.parse(await c.req.json());
    await saveOrder(c.env.DB, order);
    return c.json({ saved: true });
  } catch {
    return c.json({ error: "Invalid order" }, 400);
  }
});`,
      }],
      focusPath: "src/app.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "failure-as-missing",
      scenarioId: "load-order",
      title: "A database outage is answered as a missing or wrong order",
      outcome: "match",
      files: [{
        path: "src/app.ts",
        source: `import { Hono } from "hono";

import { loadOrder } from "./load-order";

const app = new Hono<{ Bindings: { DB: D1Database } }>();

app.get("/orders/:id", async (c) => {
  try {
    return c.json(await loadOrder(c.env.DB, c.req.param("id")));
  } catch (error) {
    const isMissing = error instanceof Error && error.message === "Order not found";
    return c.json({ error: "Could not load the order" }, isMissing ? 404 : 400);
  }
});`,
      }],
      focusPath: "src/app.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "missing-separated",
      scenarioId: "load-order",
      title: "Answer 404 for a missing order and 500 for the rest",
      outcome: "no-match",
      files: [{
        path: "src/app.ts",
        source: `import { Hono } from "hono";

import { loadOrder } from "./load-order";

const app = new Hono<{ Bindings: { DB: D1Database } }>();

app.get("/orders/:id", async (c) => {
  try {
    const order = await loadOrder(c.env.DB, c.req.param("id"));
    return order === null ? c.json({ error: "No such order" }, 404) : c.json(order);
  } catch (error) {
    console.error(error);
    return c.json({ error: "Could not load the order" }, 500);
  }
});`,
      }],
      focusPath: "src/app.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
