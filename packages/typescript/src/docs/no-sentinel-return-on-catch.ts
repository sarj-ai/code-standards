/** @fileoverview no-sentinel-return-on-catch — the documentation and executable examples of `@sarj/no-sentinel-return-on-catch`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SENTINEL_RETURN_ON_CATCH_DOCUMENTATION = {
  summary: "Disallow swallowing a caught error by returning an empty sentinel unless the error is handled or the sentinel is part of the function contract.",
  rationale: "An unreported fallback makes operational failure indistinguishable from a legitimate empty result.",
  remediation: "Let the caller handle the failure or return a typed result that distinguishes failure from absence. If you report a private failure, use only an approved code.",
  category: "correctness",
  limitations: ["A function that also returns the sentinel on a normal path is accepted, except when its `catch` answers a failed SQL read with the value for no row: an outage then reads as \"not there\". That check needs an awaited query with visible SQL and a returned null, undefined, 0 or object of empty values. An aggregate always gives a row, so `null` for a failed `COUNT` is accepted. It stays silent for a comment in the `catch`, behind it, or directly above the `try` or its first statement, a JSDoc contract that names the failure, a field that the `try` sets, a `finally`, other awaited work in the `try`, a function named for a probe, health, status or a cache, a lock, a cache table, schema state, a missing row that ends in a call such as `notFound()`, or a no-row value that it can't derive.", "Recognized predicate, safe-parse, normal-path sentinel, deliberate parse, generated-client, and configured logging patterns are excluded. Locally shadowed undefined bindings are not treated as sentinels; recognized handling patterns are not a proof that every control-flow path handles the error."],
  examples: [
    {
      id: "explicit-failure",
      title: "Distinguish a missing value from a failed read",
      outcome: "no-match",
      files: [{
        path: "src/load.ts",
        source: `type Result = { kind: "loaded"; value: string | null } | { kind: "unavailable" };

export function load(read: () => string | null): Result {
  try {
    return { kind: "loaded", value: read() };
  } catch {
    return { kind: "unavailable" };
  }
}
`,
      }],
      focusPath: "src/load.ts",
      expectedCount: 0,
      public: true,
    },
    { id: "silent-fallback", title: "Do not turn an unreported error into absence", outcome: "match", files: [{ path: "src/load.ts", source: "function load() { try { return read(); } catch { return null; } }" }], focusPath: "src/load.ts", expectedCount: 1, public: true },
    {
      id: "failed-sql-read",
      scenarioId: "sql-read",
      title: "Do not answer a failed query like a missing row",
      outcome: "match",
      files: [{
        path: "src/loan.ts",
        source: `export async function paidAt(db: D1Database, loan: string): Promise<string | null> {
  try {
    const row = await db.prepare("SELECT paid_at FROM loans WHERE id = ?").bind(loan).first<{ paid_at: string }>();
    return row?.paid_at ?? null;
  } catch {
    return null;
  }
}
`,
      }],
      focusPath: "src/loan.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "failed-sql-read-throws",
      scenarioId: "sql-read",
      title: "Let the failed query reach the caller",
      outcome: "no-match",
      files: [{
        path: "src/loan.ts",
        source: `export async function paidAt(db: D1Database, loan: string): Promise<string | null> {
  const row = await db.prepare("SELECT paid_at FROM loans WHERE id = ?").bind(loan).first<{ paid_at: string }>();
  return row?.paid_at ?? null;
}
`,
      }],
      focusPath: "src/loan.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
