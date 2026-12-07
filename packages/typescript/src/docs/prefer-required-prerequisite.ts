/** @fileoverview prefer-required-prerequisite — document a non-null execution boundary. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_REQUIRED_PREREQUISITE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Encode a required execution prerequisite in its parameter type.",
  rationale: "A nullable execution parameter admits calls that fail immediately. A required annotation lets typed callers satisfy the prerequisite before invoking the operation.",
  remediation: "Require the prerequisite in the execution helper. Preserve runtime validation where values enter from untyped or external callers and preserve any additional falsy-value constraints.",
  category: "architecture",
  autofix: "none",
  limitations: [
    "Checks the opening top-level guard of an owned implementation when it throws a builtin Error, TypeError, or RangeError for every nullish alternative of an optional or nullable object annotation.",
    "Simple narrowing adapters, void validation routines with successive guards, and a direct Cloudflare Durable Object binding lookup retain their runtime validation. Reassigned parameters, constructors and inherited contracts are excluded.",
  ],
  examples: [
    {
      id: "check-required-client",
      title: "Execution begins with a missing collaborator error",
      outcome: "match",
      files: [{ path: "read.ts", source: "interface Store { get(): string } function read(store?: Store) { if (!store) throw new TypeError('Store required'); return store.get(); }" }],
      focusPath: "read.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "required-client-type",
      title: "Require the collaborator in the operation signature",
      outcome: "no-match",
      files: [{ path: "read.ts", source: "interface Store { get(): string } function read(store: Store) { return store.get(); }" }],
      focusPath: "read.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
