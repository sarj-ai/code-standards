/** @fileoverview no-delete-from-object-copy — Build an object copy without the property being omitted. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_DELETE_FROM_OBJECT_COPY_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Build an object copy without the property being omitted.",
  rationale: "Copying an object and immediately deleting a property takes two steps to state the desired shape.",
  remediation: "Use object rest destructuring. Destructure the spread copy when the original may have accessors whose evaluation must be preserved.",
  category: "maintainability",
  autofix: "safe",
  limitations: [
    "Checks a standalone delete of a static property immediately after declaring a new const from a single object spread, with scope resolution linking the receiver to that declaration.",
    "Shared state, environment or DOM mutations, dynamic keys, generated sources and other intervening operations are outside the rule.",
    "Safe autofix rewrites unannotated `const copy = { ...input }; delete copy.prop;` pairs into `const { prop: _prop, ...copy } = { ...input };`, preserving the spread expression on the right-hand side and physical line structure. It reports without fixing when the copy has a type annotation, uses computed property access, deletes a non-identifier, reserved, or prototype-sensitive property (`__proto__`, `constructor`, `prototype`), copies `this`, sits in a generic declaration, is used later for anything but reading, writing or deleting another property, `JSON.stringify(copy)` or `Object.keys(copy)` (the new copy has no such property in its type, and calling a method on it does not count as reading), collides with an existing `_prop` binding or reference in enclosing or nested scopes, contains `eval` or `with`, or has comments inside or between the two statements.",
  ],
  examples: [
    {
      id: "copy-then-delete",
      title: "The temporary copy has one property removed",
      outcome: "match",
      files: [{ path: "scenario.ts", source: "function sanitize(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; return JSON.stringify(copy); }" }],
      fixedFiles: [{ path: "scenario.ts", source: "function sanitize(input: { id?: string; title: string }) { const { id: _id, ...copy } = { ...input }; return JSON.stringify(copy); }" }],
      focusPath: "scenario.ts",
      expectedCount: 1,
      public: true,
    },
    { id: "omit-in-construction", title: "Object rest expresses the result directly", outcome: "no-match", files: [{ path: "scenario.ts", source: "function sanitize(input: { id?: string; title: string }) { const { id: _id, ...copy } = { ...input }; return copy; }" }], focusPath: "scenario.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
