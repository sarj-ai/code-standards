/** @fileoverview no-cross-request-promise — the documentation and executable examples of `@sarj/no-cross-request-promise`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_CROSS_REQUEST_PROMISE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not let a request of a Cloudflare Worker wait for a promise that another request started.",
  rationale:
    "In a Cloudflare Worker, I/O belongs to the request that started it. If that request ends before the work settles, a stored promise can remain pending or reject when a later request waits for it. A reset inside cancelled work might never run, leaving the same stored promise for subsequent requests.",
  remediation:
    "Keep the finished value or a flag set after success at module scope. Until one request succeeds, let each request run its own repeatable work, such as `CREATE TABLE IF NOT EXISTS`. Store fetched values after `await`. For work that must run once, use a durable claim or a provider idempotency key.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Applies to files in a folder with `wrangler.jsonc`, `wrangler.json` or `wrangler.toml`: the nearest one with a wrangler file or a `package.json`, up to the working directory. Node servers may share promises.",
    "Reports a module variable, property or map entry that a function assigns a pending promise and a function of the same file awaits or returns. It follows promise chains and native promise combinators with inline arrays. An opaque wrapper around a wait can hide it. Each variable receives at most one report.",
    "The work must show I/O in this file, such as global `fetch`, SQL execution, a service binding fetch or a lookup on `caches.default`. The rule follows calls to same-file helpers and callbacks in promise chains. Passing a callback to an opaque helper does not show whether it uses the callback to settle the promise.",
    "A proven handoff to a Worker execution context's `waitUntil` in the invocation that starts the work, or to an imported helper such as `after` or `deferWrites`, suppresses the warning. A context that is destructured or has an inline structural type is not recognized. The runtime still limits how long that work can continue after the response.",
    "Skips work without visible I/O, pending-work sets, class fields and factory-local memos. Work that the same function awaited before it stored the promise is taken as settled. Map keys known to be invocation-local and distinct static keys are treated separately. A string request ID can be reused across invocations.",
    "Misses `caches.open`, a promise kept on `globalThis` and work that a constant holds before it is awaited. May report a synchronous in-memory SQLite driver, a store in only one branch whose other branch returns, and a read after both branches stored fresh work with an `await` before one of the stores.",
    "A promise chain used as a lock is reported only when the chain shows I/O.",
    "Code outside the Worker is skipped: `.tsx` files, `use client`, React hooks, browser-only globals, `fetch` with a relative URL, folders named `client`, `react-app` or `testing`, a `tools` folder beside the wrangler file, `scripts`, `*.config.ts`, `*.setup.ts`, files with a shebang, `argv`, a Node HTTP listener without a Worker bridge, `@hono/node-server`, `Bun.serve`, `import.meta.env` or the metadata server of Google Cloud, tests and generated files.",
  ],
  examples: [
    {
      id: "flag-after-success",
      scenarioId: "schema",
      title: "Set a flag after the work succeeded",
      outcome: "no-match",
      files: [
        {
          path: "src/schema.ts",
          source: 'let schemaReady = false;\n\nexport async function ensureSchema(db: D1Database): Promise<void> {\n  if (schemaReady) return;\n  await db.prepare("CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY)").run();\n  schemaReady = true;\n}\n',
        },
        { path: "wrangler.jsonc", source: '{ "name": "orders", "main": "src/index.ts" }\n' },
      ],
      focusPath: "src/schema.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "shared-schema-promise",
      scenarioId: "schema",
      title: "Do not keep the promise for later requests",
      outcome: "match",
      files: [
        {
          path: "src/schema.ts",
          source: 'let schemaReady: Promise<unknown> | null = null;\n\nexport async function ensureSchema(db: D1Database): Promise<void> {\n  schemaReady ??= db.prepare("CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY)").run().catch((error: unknown) => {\n    schemaReady = null;\n    throw error;\n  });\n  await schemaReady;\n}\n',
        },
        { path: "wrangler.jsonc", source: '{ "name": "orders", "main": "src/index.ts" }\n' },
      ],
      focusPath: "src/schema.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "shared-fetch",
      scenarioId: "fetch",
      title: "Do not share a running request",
      outcome: "match",
      files: [
        {
          path: "src/rates.ts",
          source: 'const running = new Map<string, Promise<string>>();\n\nexport async function rateOf(currency: string): Promise<string> {\n  const known = running.get(currency);\n  if (known !== undefined) return known;\n  const rate = readRate(currency);\n  running.set(currency, rate);\n  return rate;\n}\n\nasync function readRate(currency: string): Promise<string> {\n  const response = await fetch(`https://rates.example/${currency}`);\n  return response.text();\n}\n',
        },
        { path: "wrangler.toml", source: 'name = "rates"\nmain = "src/index.ts"\n' },
      ],
      focusPath: "src/rates.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "finished-value",
      scenarioId: "fetch",
      title: "Share the finished value",
      outcome: "no-match",
      files: [
        {
          path: "src/rates.ts",
          source: 'const rates = new Map<string, string>();\n\nexport async function rateOf(currency: string): Promise<string> {\n  const known = rates.get(currency);\n  if (known !== undefined) return known;\n  const response = await fetch(`https://rates.example/${currency}`);\n  const rate = await response.text();\n  rates.set(currency, rate);\n  return rate;\n}\n',
        },
        { path: "wrangler.toml", source: 'name = "rates"\nmain = "src/index.ts"\n' },
      ],
      focusPath: "src/rates.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
