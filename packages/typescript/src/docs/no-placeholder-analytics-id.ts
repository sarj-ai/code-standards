/** @fileoverview no-placeholder-analytics-id — the documentation and executable examples of `@sarj/no-placeholder-analytics-id`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_PLACEHOLDER_ANALYTICS_ID_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not send a placeholder string as an analytics entity id.",
  rationale:
    "A placeholder in an `*_id` property looks like a real entity in reporting, so per-entity counts and joins include an entity that does not exist.",
  remediation: "Omit the property, or send null, when the event has no entity yet.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "An analytics call is a call whose callee name matches `callees` (default: `track`, `trackSomething`, `capture` and `logEvent`, as a function or a member call; `trackById` and `trackByIndex` are skipped, and with the default pattern a member call needs an analytics-looking receiver such as `posthog` or `analytics`, so `camera.capture()` is not one). Its property object is the last object literal argument, plus a nested `properties` object.",
    "Properties whose key is `id`, ends in `_id`, or ends in `Id` or `ID` are checked. The value may be the literal itself, a `??`, `||` or `&&` fallback to it, or a conditional branch. Values built in a separate variable are not followed.",
  ],
  examples: [
    {
      id: "null-when-absent",
      title: "Send null when there is no entity",
      outcome: "no-match",
      files: [{ path: "src/editor.ts", source: "export function onOpen(itemId: string | null): void {\n  trackItemOpened({ item_id: itemId });\n}\n" }],
      focusPath: "src/editor.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "placeholder-id",
      title: "Send a placeholder id",
      outcome: "match",
      files: [{ path: "src/editor.ts", source: "export function onOpen(itemId: string | null): void {\n  trackItemOpened({ item_id: itemId ?? \"new\" });\n}\n" }],
      focusPath: "src/editor.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
