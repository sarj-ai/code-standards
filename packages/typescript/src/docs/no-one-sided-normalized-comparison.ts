/** @fileoverview no-one-sided-normalized-comparison — the documentation and executable examples of `@sarj/no-one-sided-normalized-comparison`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_ONE_SIDED_NORMALIZED_COMPARISON_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not compare a normalized value with an operand that was never normalized.",
  rationale:
    "When only one operand passes through a normalize or serialize call, equal values stored in different spellings compare as different, so a dirty check or duplicate check reports a change that is not one.",
  remediation: "Pass both operands through the same normalizer, or compare two values that were normalized when they were created.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "A normalizer is a call whose callee name matches `normalizers` (default `normalize*` and `serialize*`, case-insensitive). `JSON.stringify` is not one by default.",
    "An operand counts as normalized when it contains such a call or is a const initialised from one (bindings are followed up to four deep); the other operand is exempt when its own name starts with `normalized`, `canonical` or `serialized`. Comparisons against a literal, null or undefined are skipped, as are comparisons of a normalized value with the normalizer's own input (a changed-or-not test) and with a ref's `.current`.",
  ],
  examples: [
    {
      id: "both-normalized",
      title: "Normalize both operands",
      outcome: "no-match",
      files: [{ path: "src/dirty.ts", source: "declare function normalize(value: string): string;\n\nexport function isDirty(draft: string, saved: string): boolean {\n  return normalize(draft) !== normalize(saved);\n}\n" }],
      focusPath: "src/dirty.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "one-side-normalized",
      title: "Normalize one operand",
      outcome: "match",
      files: [{ path: "src/dirty.ts", source: "declare function normalize(value: string): string;\n\nexport function isDirty(draft: string, saved: string): boolean {\n  return normalize(draft) !== saved;\n}\n" }],
      focusPath: "src/dirty.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
