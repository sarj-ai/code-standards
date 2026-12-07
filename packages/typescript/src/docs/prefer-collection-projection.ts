/** @fileoverview prefer-collection-projection — Build a returned array with a direct collection projection. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_COLLECTION_PROJECTION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Build a returned array with a direct collection projection.",
  rationale: "An empty array and an adjacent push loop spread a single projection across several statements.",
  remediation: "Use Array.from(iterable, project) for a direct projection. Use a single-pass filter and projection when items can be skipped.",
  category: "maintainability",
  limitations: [
    "Checks a fresh const array built by one synchronous for-of with one push and optionally an initial continue guard, then immediately returned.",
    "Awaited operations, spreads into the accumulator, aliases, extra writes, tests, and generated sources are excluded.",
  ],
  examples: [
    { id: "push-projection", title: "The loop only projects headings", outcome: "match", files: [{ path: "headings.ts", source: "function headings(text: string) { const names: string[] = []; for (const match of text.matchAll(HEADING)) { names.push(match[0]); } return names; }" }], focusPath: "headings.ts", expectedCount: 1, public: true },
    { id: "direct-projection", title: "The returned array is the projection", outcome: "no-match", files: [{ path: "headings.ts", source: "function headings(text: string) { return Array.from(text.matchAll(HEADING), match => match[0]); }" }], focusPath: "headings.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
