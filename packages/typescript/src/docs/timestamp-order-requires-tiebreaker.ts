/** @fileoverview timestamp-order-requires-tiebreaker — Documentation and executable examples of the timestamp-order-requires-tiebreaker rule. */

import type { RuleDocumentation } from "../documentation.js";

export const TIMESTAMP_ORDER_REQUIRES_TIEBREAKER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Add a deterministic tiebreaker to bounded timestamp-ordered SQL reads.",
  rationale: "Equal timestamps leave the selection at a page or top-N boundary unspecified. A unique secondary key makes the order stable.",
  remediation: "Append a stable unique key to ORDER BY. For keyset pagination, use the complete ordering tuple in the cursor predicate.",
  category: "correctness",
  limitations: [
    "Checks static SQL passed directly to prepare and bounded by LIMIT, OFFSET or FETCH. Only simple unquoted *_at columns are classified as timestamps.",
    "Grouped or distinct queries, FETCH WITH TIES, unbounded reads, and projections of the timestamp alone are excluded. Schema uniqueness and query performance require separate review.",
  ],
  examples: [
    { id: "bounded-timestamp", title: "Timestamp ties make this page unstable", outcome: "match", files: [{ path: "src/repo.ts", source: "db.prepare('SELECT id, created_at FROM items ORDER BY created_at DESC LIMIT ?').bind(limit).all();" }], focusPath: "src/repo.ts", expectedCount: 1, public: true },
    { id: "stable-page", title: "A unique identifier breaks timestamp ties", outcome: "no-match", files: [{ path: "src/repo.ts", source: "db.prepare('SELECT id, created_at FROM items ORDER BY created_at DESC, id DESC LIMIT ?').bind(limit).all();" }], focusPath: "src/repo.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
