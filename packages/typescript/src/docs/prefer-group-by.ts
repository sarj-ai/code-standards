/** @fileoverview prefer-group-by — Group an iterable with Map.groupBy. */
import type { RuleDocumentation } from "../documentation.js";

export const PREFER_GROUP_BY_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Group an iterable with Map.groupBy.",
  rationale: "A fresh Map used only to group items repeats the bucket lookup, initialization and write.",
  remediation: "Use Map.groupBy with a key selector. Preserve the original iteration order and any filter.",
  category: "maintainability",
  limitations: ["Checks fresh native Map accumulators with single-item buckets whose key is a stable local or a field of the item. Projections, additional writes, previously populated maps and maps typed with non-empty tuples are excluded, as are loops that await the key or skip items by it or by an object on the way to it, because Map.groupBy can't await and would keep the skipped value in its type."],
  examples: [
    { id: "manual-bucket", title: "Every iteration maintains a bucket", outcome: "match", files: [{ path: "group.ts", source: "function group(rows: { key: string }[]) { const groups = new Map<string, { key: string }[]>(); for (const row of rows) { const key = row.key; const bucket = groups.get(key) ?? []; bucket.push(row); groups.set(key, bucket); } return groups; }" }], focusPath: "group.ts", expectedCount: 1, public: true },
    { id: "group-by-key", title: "The key selector declares the grouping", outcome: "no-match", files: [{ path: "group.ts", source: "function group(rows: { key: string }[]) { return Map.groupBy(rows, row => row.key); }" }], focusPath: "group.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
