/** @fileoverview no-raw-sql-in-tests — documentation and executable examples for database tests at the owning boundary. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_RAW_SQL_IN_TESTS_DOCUMENTATION = {
  summary: "Exercise the owning store or service instead of executing raw SQL in tests.",
  rationale: "Direct SQL duplicates persistence details and lets tests pass while repository behavior, transaction ownership, or query semantics have changed.",
  remediation: "Set up supported state through the owning store or use a shared test-support fixture. Assert observable results through the store or service.",
  category: "testing",
  defaultLevel: "warning",
  limitations: ["Checks visible SELECT statements in prepare and exec calls on Node DatabaseSync instances, Cloudflare environment bindings, and unchanged local aliases of those connections. Migration and test-support paths are excluded, and tests can still seed or deliberately corrupt fixture state through direct writes."],
  examples: [
    { id: "query-through-binding", title: "Querying the database bypasses the store under test", outcome: "match", files: [{ path: "leases.test.ts", source: "import { env } from 'cloudflare:workers'; const result = await env.LEASE_DB.prepare('SELECT key FROM leases').all();" }], focusPath: "leases.test.ts", expectedCount: 1, public: true },
    { id: "query-through-store", title: "Exercise the owning store", outcome: "no-match", files: [{ path: "leases.test.ts", source: "import { env } from 'cloudflare:workers'; const store = new LeaseStore(env.LEASE_DB); expect(await store.list()).toHaveLength(1);" }], focusPath: "leases.test.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
