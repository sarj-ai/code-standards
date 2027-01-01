/** @fileoverview prefer-collection-projection — Build returned collections and simple searches with direct functional operations. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_COLLECTION_PROJECTION_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Build returned collections and simple searches with direct functional operations.",
  rationale: "An empty container and an adjacent loop, or a boilerplate search loop returning the first match or toggling a boolean flag, spread a single declarative operation across several statements.",
  remediation: "Use Array.from(iterable, project), Object.fromEntries(...), new Map(...), .find(...), or .some(...) to express the transformation or search directly.",
  category: "maintainability",
  autofix: "safe",
  limitations: [
    "Checks single-purpose synchronous for-of loops that build and immediately return a fresh const array, an Object.entries object, or a fresh Map, as well as first-match return loops and boolean-flag break loops.",
    "Awaited operations, iterator-method calls (.values(), .keys(), .entries(), .matchAll()) for search loops, spreads into the accumulator, aliases, extra writes, tests, and generated sources are excluded.",
    "Safe autofix rewrites unguarded, unannotated array projection loops (`const arr = []; for (const x of iter) { arr.push(expr); } return arr;`) into `return Array.from(iter, (x) => expr);`, parenthesizing object-literal or sequence bodies and wrapping destructured loop bindings. Guarded loops (`if (...) continue`), unions of collections, typed accumulator declarations (`const arr: T[] = []`), `Object.fromEntries`, `new Map`, `.find`, and `.some` patterns, shadowed or mutated `Array` bindings, `eval` or `with`, control transfers in loop patterns, and comments inside the three-statement span are reported without a fix.",
  ],
  examples: [
    {
      id: "push-projection",
      title: "The loop only projects headings",
      outcome: "match",
      files: [{ path: "headings.ts", source: "function headings(text: string) { const names = []; for (const match of text.matchAll(HEADING)) { names.push(match[0]); } return names; }" }],
      fixedFiles: [{ path: "headings.ts", source: "function headings(text: string) { return Array.from(text.matchAll(HEADING), (match) => match[0]); }" }],
      focusPath: "headings.ts",
      expectedCount: 1,
      public: true,
    },
    { id: "direct-projection", title: "The returned array is the projection", outcome: "no-match", files: [{ path: "headings.ts", source: "function headings(text: string) { return Array.from(text.matchAll(HEADING), (match) => match[0]); }" }], focusPath: "headings.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
