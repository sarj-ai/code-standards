/** @fileoverview no-quadratic-lookup-in-loop — the documentation and executable examples of `@sarj/no-quadratic-lookup-in-loop`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_QUADRATIC_LOOKUP_IN_LOOP_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Hoist repeated Array lookups out of loops into a Set or Map.",
  rationale:
    "Calling `Array.prototype.includes()`, `.indexOf()`, `.lastIndexOf()`, or key-equality `.find()`, `.findIndex()`, `.findLast()`, `.findLastIndex()`, `.some()`, or `.filter()` inside a loop or outer array callback performs a linear scan on every iteration, turning simple joins, grouping, and membership checks into O(n*m) work. Loop-invariant lookups inside an iteration repeat an O(m) scan on every iteration unnecessarily.",
  remediation:
    "Build `new Set(items)` before the loop for membership checks, index `items` into a `Map` for keyed or index lookups, pre-group `items` with `Map.groupBy()` for keyed `.filter()` buckets, group by one key of a multi-key predicate and check the other keys within that group, or hoist loop-invariant lookup results before the loop.",
  category: "performance",
  autofix: "safe",
  limitations: [
    "Requires type-aware linting (`tsrs`) to prove the lookup receiver is an unbounded `Array`, `ReadonlyArray`, open tuple, or large tuple (including nullable unions via optional chaining), so `string.includes()`, `string.indexOf()`, and custom collections are never reported.",
    "For predicate methods (`.find()`, `.findIndex()`, `.findLast()`, `.findLastIndex()`, `.some()`, `.filter()`), flags direct key-equality predicates (`(row) => row.id === target`, destructured parameters, static computed keys, and keys with a static string `??` fallback such as `(row.id ?? \"?\") === target`) rather than arbitrary predicate searches.",
    "A predicate that joins conditions with `&&` is reported when each condition is a key equality and at least one compared value changes with the loop, such as `row.model === model && row.pad === pad`. The lookup stays unreported when a condition is a range check, a computed check, an `||` or a comparison with a literal such as `row.kind === \"text\"`, and when the loop changes the array.",
    "Small static arrays, fixed-length tuples, `Set`/`Map` literals, and `Object.keys`/`values`/`entries` objects (8 elements or fewer, including non-expanding transforms), arrays created or reassigned inside the loop body, lookups followed unconditionally by loop exit, test files, and generated files are excluded.",
    "The autofix covers `.includes()` on a named array inside an inline callback of an array method when only reads run between the new `Set` and the last lookup. Lookups inside loops or nested callbacks, narrowed or reassigned arrays, and statements that call other functions first need a manual change.",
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
      fixedFiles: [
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
    {
      id: "composite-lookup-before",
      scenarioId: "composite-lookup",
      title: "Every item scans all rows for two matching fields",
      outcome: "match",
      files: [
        {
          path: "src/prices.ts",
          source:
            "interface Price { sku: string; region: string; cents: number }\n" +
            "\n" +
            "export function prices(skus: readonly string[], rows: readonly Price[], region: string): (Price | undefined)[] {\n" +
            "  return skus.map((sku) => rows.find((row) => row.sku === sku && row.region === region));\n" +
            "}\n",
        },
      ],
      focusPath: "src/prices.ts",
      expectedCount: 1,
    },
    {
      id: "composite-lookup-after",
      scenarioId: "composite-lookup",
      title: "Each item checks only the rows in its own group",
      outcome: "no-match",
      files: [
        {
          path: "src/prices.ts",
          source:
            "interface Price { sku: string; region: string; cents: number }\n" +
            "\n" +
            "export function prices(skus: readonly string[], rows: readonly Price[], region: string): (Price | undefined)[] {\n" +
            "  const bySku = Map.groupBy(rows, (row) => row.sku);\n" +
            "  return skus.map((sku) => bySku.get(sku)?.find((row) => row.region === region));\n" +
            "}\n",
        },
      ],
      focusPath: "src/prices.ts",
      expectedCount: 0,
    },
  ],
} as const satisfies RuleDocumentation;
