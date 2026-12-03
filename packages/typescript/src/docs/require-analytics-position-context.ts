/** @fileoverview require-analytics-position-context — the documentation and executable examples of `@sarj/require-analytics-position-context`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_ANALYTICS_POSITION_CONTEXT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Require a page, offset or first-page property beside an analytics position.",
  rationale:
    "A list position only means something relative to the page it counts from. Without that context, position 3 on the first page and on the ninth page fall into one bucket.",
  remediation: "Add `page`, `offset` or `is_first_page` to the same event, or compute an absolute position.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "An analytics call is a call whose callee name matches `callees` (default: `track`, `trackSomething`, `capture` and `logEvent`; a member call needs an analytics-looking receiver such as `posthog`, so `camera.capture()` is not one). Its property object is the last object literal argument, plus a nested `properties` object.",
    "Numeric properties named `position`, `index` or `rank`, or ending in `_position`, `_index` or `_rank`, are checked; a string value such as `position: \"sidebar\"` and step, tab, scroll, slide or carousel positions are not. A sibling named `page`, `page_number`, `page_no`, `page_index`, `current_page`, `offset`, `page_offset`, `cursor` or `is_first_page` (any case style) satisfies the check; `page` and its variants must not hold a string literal.",
    "An object with a spread element is skipped, because the spread may carry the page context.",
  ],
  examples: [
    {
      id: "position-with-page",
      title: "Send the page flag with the position",
      outcome: "no-match",
      files: [{ path: "src/table.ts", source: "export function onRowClick(row: number, first: boolean): void {\n  trackRowOpened({ row_position: row, is_first_page: first });\n}\n" }],
      focusPath: "src/table.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "position-alone",
      title: "Send a position alone",
      outcome: "match",
      files: [{ path: "src/table.ts", source: "export function onRowClick(row: number): void {\n  trackRowOpened({ row_position: row });\n}\n" }],
      focusPath: "src/table.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
