/** @fileoverview no-swap-prone-positional-parameters — document interchangeable positional primitives. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SWAP_PRONE_POSITIONAL_PARAMETERS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Distinguish swap-prone positional string and number parameters.",
  rationale: "A type checker accepts reversed arguments when distinct roles share a primitive annotation. Named options or distinct domain types let the call site state each role.",
  remediation: "Group the parameters in a named object and update the callers, or use distinct branded types when the positional calling convention is required.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Checks named implementations with two same-type positional identifiers annotated directly as string or number. Names must contain a risky word such as source, target, expected, actual, path or token.",
    "Checks ordinary function declarations, direct const function initializers, and classes with an owned method or constructor. Overload, decorator, inheritance, contextual signature, callback, type-predicate, test and generated boundaries are excluded.",
    "Different primitive types, numbered repetitions of one role, and ID pairs owned by @sarj/prefer-nominal-id-types are excluded.",
    "Bare relative words such as previous and next count when paired with their opposite. Compound role names such as previousPath are checked as written.",
  ],
  examples: [
    {
      id: "positional-cutoffs",
      title: "Two positional cutoff strings can be swapped",
      outcome: "match",
      files: [{ path: "cleanup.ts", source: "function purgeExpired(terminalBefore: string, mappingBefore: string) { return { terminalBefore, mappingBefore }; }" }],
      focusPath: "cleanup.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "named-cutoffs",
      title: "Put each cutoff under its own option name",
      outcome: "no-match",
      files: [{ path: "cleanup.ts", source: "function purgeExpired(cutoffs: { terminalBefore: string; mappingBefore: string }) { return cutoffs; }" }],
      focusPath: "cleanup.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
