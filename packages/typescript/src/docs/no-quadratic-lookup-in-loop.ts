/** @fileoverview no-quadratic-lookup-in-loop — the documentation and executable examples of `@sarj/no-quadratic-lookup-in-loop`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_QUADRATIC_LOOKUP_IN_LOOP_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Hoist repeated Array includes() or find() lookups out of loops into a Set or Map.",
  rationale:
    "Calling `Array.prototype.includes()` or key-equality `Array.prototype.find()` inside a loop or outer array callback performs a linear scan on every iteration, turning simple joins and membership checks into O(n*m) work.",
  remediation:
    "Build `new Set(items)` before the loop for membership checks or `new Map(items.map((item) => [item.id, item]))` for keyed lookups.",
  category: "performance",
  limitations: [
    "Requires type-aware linting (`tsrs`) to prove the lookup receiver is an `Array` or `ReadonlyArray`, so `string.includes()` and custom collections are never reported.",
    "For `.find()`, flags direct key-equality predicates (`(row) => row.id === target`) rather than arbitrary predicate searches.",
    "Small static constant arrays (8 elements or fewer), arrays created inside the loop body, test files, and generated files are excluded.",
  ],
  examples: [
    {
      id: "quadratic-lookup-before",
      scenarioId: "quadratic-lookup",
      title: "Linear array lookup inside a loop",
      outcome: "match",
      files: [
        {
          path: "src/filter.ts",
          source:
            "export function filterAllowed(items: readonly string[], allowed: readonly string[]): string[] {\n" +
            "  return items.filter((item) => allowed.includes(item));\n" +
            "}\n",
        },
      ],
      focusPath: "src/filter.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "quadratic-lookup-after",
      scenarioId: "quadratic-lookup",
      title: "Hoisted Set membership lookup",
      outcome: "no-match",
      files: [
        {
          path: "src/filter.ts",
          source:
            "export function filterAllowed(items: readonly string[], allowed: readonly string[]): string[] {\n" +
            "  const allowedSet = new Set(allowed);\n" +
            "  return items.filter((item) => allowedSet.has(item));\n" +
            "}\n",
        },
      ],
      focusPath: "src/filter.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
