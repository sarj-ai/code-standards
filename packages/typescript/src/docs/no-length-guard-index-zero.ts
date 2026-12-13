/** @fileoverview no-length-guard-index-zero — documentation and executable examples for `@sarj/no-length-guard-index-zero`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_LENGTH_GUARD_INDEX_ZERO_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Destructure the first array element and narrow it instead of guarding length and re-checking index zero.",
  rationale:
    "Under `noUncheckedIndexedAccess`, checking `items.length > 0` or `items.length === 1` does not narrow `items[0]`, so readers end up adding `!`, `?.`, `??`, or a redundant `if (!first)` check. Destructuring `const [first] = items` carries the presence proof directly in the type system.",
  remediation:
    "Destructure `const [first] = items` and branch on `first !== undefined`, or `const [only, extra] = items` and check `only !== undefined && extra === undefined` for singleton checks.",
  category: "maintainability",
  limitations: [
    "Requires type-aware mode (`tsrs`) and inspects arrays, tuples, unions of arrays/tuples, and standard DOM array-like collections (`FileList`, `NodeList`, `HTMLCollection`) for both `[0]` and `.at(0)` reads.",
    "Exempts arrays whose element type permits `undefined` (including unconstrained generic type parameters), `null`-permitting elements for null-sensitive checks, `boolean` elements for truthiness checks, string receivers, and index-zero assignment targets (`items[0] = ...`).",
    "In inline logical/ternary expressions, reports `!`, `??`/`||` fallbacks, and explicit `undefined`/`null` comparisons so concise expression-level optional chains remain readable. Test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "length-guard-with-non-null-assertion",
      title: "Guarding length before reading index zero forces a redundant non-null assertion or check",
      outcome: "match",
      files: [
        {
          path: "src/leader.ts",
          source:
            "export function firstLabel(items: readonly string[]): string | null {\n" +
            "  if (items.length === 0) return null;\n" +
            "  return items[0]!;\n" +
            "}\n",
        },
      ],
      focusPath: "src/leader.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "destructured-first-witness",
      title: "Destructure the first element and narrow it directly",
      outcome: "no-match",
      files: [
        {
          path: "src/leader.ts",
          source:
            "export function firstLabel(items: readonly string[]): string | null {\n" +
            "  const [first] = items;\n" +
            "  return first === undefined ? null : first;\n" +
            "}\n",
        },
      ],
      focusPath: "src/leader.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
