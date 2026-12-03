/** @fileoverview no-time-derived-list-key — the documentation and executable examples of `@sarj/no-time-derived-list-key`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_TIME_DERIVED_LIST_KEY_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not key a live list or a lookup map by a timestamp field alone.",
  rationale:
    "Two streamed events can share one millisecond, and a replayed or reordered event keeps its time while the row it replaces does not. A key made only from `timestamp`, `time` or `created_at` then merges, drops or remounts rows.",
  remediation: "Key by a stable event id or a sequence number; a time field may be part of the key when an id is too.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Only files whose path matches `pathPatterns` (default: path segments named or starting with `feed`, `stream`, `streaming`, `live`, `realtime`, `timeline`, `log` or `logs`, such as `live/` or `live-feed.tsx`; a longer word like `delivery` does not match) are checked.",
    "React `key` attributes and `.set()` on a binding initialised with `new Map(...)`, directly or inside a ref, are checked. A key that also reads an id, uuid, index or sequence name is accepted.",
    "Keys built in a separate variable before the JSX are not followed.",
  ],
  examples: [
    {
      id: "event-id-key",
      title: "Key rows by event id",
      outcome: "no-match",
      files: [{
        path: "src/feed/rows.tsx",
        source: "export function Rows({ events }: { events: { id: string; text: string }[] }) {\n  return events.map((event) => <p key={event.id}>{event.text}</p>);\n}\n",
      }],
      focusPath: "src/feed/rows.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "timestamp-key",
      title: "Key rows by timestamp",
      outcome: "match",
      files: [{
        path: "src/feed/rows.tsx",
        source: "export function Rows({ events }: { events: { timestamp: number; text: string }[] }) {\n  return events.map((event) => <p key={event.timestamp}>{event.text}</p>);\n}\n",
      }],
      focusPath: "src/feed/rows.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
