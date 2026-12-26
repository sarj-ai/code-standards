/** @fileoverview no-independent-await-in-loop — the documentation and executable examples of `@sarj/no-independent-await-in-loop`. */
import type { RuleDocumentation } from "../documentation.js";

export const NO_INDEPENDENT_AWAIT_IN_LOOP_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Run independent items together instead of waiting for each one in a loop.",
  rationale:
    "A loop that awaits one item after another takes the sum of all waits. When no turn needs an earlier one, that time buys nothing: ten requests of 200 ms take two seconds instead of a fifth of one.",
  remediation:
    "Send one request for all items when the other side has one, such as a single statement for many rows. Otherwise start the items together with a limit: take the list in chunks and await `Promise.all` for each chunk.",
  category: "performance",
  limitations: [
    "Replaces the native `no-await-in-loop` and reports a part of what that rule reports: one finding for each loop, at its first independent `await`.",
    "Not reported when a later turn needs an earlier one: an awaited result, a failure or a changed state ends the loop, or a later call reads a value that an earlier turn awaited. Collecting results does not count, and throwing counts only when it depends on what earlier turns changed, such as a failure count.",
    "Not reported when the loop sets its own pace: it takes chunks, awaits a `Promise.all` over a list or a helper with a limit, sleeps, writes to a stream or appends to one file, runs the item as a step (`await step()`, `await step.run()`), yields, shares its counter, queue or iterator with other workers, or adds to the list it walks.",
    "Not reported when the calls share one database transaction: a receiver or argument from outside the loop that is named `tx`, `trx` or `transaction`, has a written type such as `PoolClient` or one that ends in `Transaction`, or is the parameter of a callback given to a `transaction` call, or was sent `BEGIN` or `startTransaction()` before the loop. An options object such as `{ tx }` counts as well. The name `client` alone proves nothing.",
    "A `while` loop counts as a list when it uses up a local queue or moves a counter by one. Other `while` loops are read as waiting or polling.",
    "Story and generated files are not read, and the managed preset turns the rule off in tests, where one case after another is clearer.",
    "Order that only the other side knows about, such as migrations that build on each other, is not visible in the code. State it in the reason of a disable comment.",
  ],
  examples: [
    {
      id: "waits-for-each-item",
      title: "No order needs the one before it",
      outcome: "match",
      files: [{
        path: "load-orders.ts",
        source: `export async function loadOrders(ids: readonly string[], load: (id: string) => Promise<string>): Promise<string[]> {
  const orders: string[] = [];
  for (const id of ids) {
    orders.push(await load(id));
  }
  return orders;
}
`,
      }],
      focusPath: "load-orders.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "runs-chunks-together",
      title: "Five orders load at a time",
      outcome: "no-match",
      files: [{
        path: "load-orders.ts",
        source: `const ORDERS_AT_ONCE = 5;

export async function loadOrders(ids: readonly string[], load: (id: string) => Promise<string>): Promise<string[]> {
  const orders: string[] = [];
  for (let start = 0; start < ids.length; start += ORDERS_AT_ONCE) {
    const chunk = ids.slice(start, start + ORDERS_AT_ONCE);
    orders.push(...(await Promise.all(chunk.map(async (id) => load(id)))));
  }
  return orders;
}
`,
      }],
      focusPath: "load-orders.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "stops-at-first-success",
      title: "The result decides whether to go on",
      outcome: "no-match",
      files: [{
        path: "send-with-retry.ts",
        source: `export async function sendWithRetry(send: (attempt: number) => Promise<boolean>): Promise<boolean> {
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    if (await send(attempt)) return true;
  }
  return false;
}
`,
      }],
      focusPath: "send-with-retry.ts",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
