/** @fileoverview no-quadratic-lookup-in-loop — the documentation and executable examples of `@sarj/no-quadratic-lookup-in-loop`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_QUADRATIC_LOOKUP_IN_LOOP_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Hoist repeated Array lookups out of loops into a Set or Map.",
  rationale:
    "Calling `Array.prototype.includes()`, `.indexOf()`, `.lastIndexOf()`, or key-equality `.find()`, `.findIndex()`, `.findLast()`, `.findLastIndex()`, `.some()`, `.filter()`, or negated `.every()` — as well as `Object.keys(obj).includes()` — inside a loop or outer array callback performs a linear scan on every iteration, turning simple joins, grouping, and membership checks into O(n*m) work. Loop-invariant lookups inside an iteration repeat an O(m) scan on every iteration unnecessarily.",
  remediation:
    "Build `new Set(items)` before the loop for membership checks, use `Object.hasOwn(obj, key)` instead of `Object.keys(obj).includes(key)`, index `items` into a `Map` for keyed or index lookups, pre-group `items` with `Map.groupBy()` for keyed `.filter()` buckets, group by one key of a multi-key predicate and check the other keys within that group, or hoist loop-invariant lookup results before the loop. When the loop itself pushes to the array, keep a `Set` or `Map` of its keys beside it and update both together, or build the `Map` first and read the array from its values.",
  category: "performance",
  autofix: "safe",
  limitations: [
    "Requires type-aware linting (`tsrs`) to prove the lookup receiver is an unbounded `Array`, `ReadonlyArray`, open tuple, or large tuple (including nullable unions via optional chaining), so `string.includes()`, `string.indexOf()`, and custom collections are never reported. `Object.keys(obj)` on a stable outer object is also checked and advises `Object.hasOwn(obj, key)` without autofix.",
    "For predicate methods (`.find()`, `.findIndex()`, `.findLast()`, `.findLastIndex()`, `.some()`, `.filter()`, and negated `.every((row) => row.id !== target)`), flags direct key-equality predicates (`(row) => row.id === target`, destructured parameters, static computed keys, zero-argument `.toLowerCase()`/`.toUpperCase()`/`.trim()` normalization, and keys with a static string `??` fallback such as `(row.id ?? \"?\") === target`) rather than arbitrary predicate searches.",
    "A predicate that joins conditions with `&&` (or `||` in negated `.every()`) is reported when each condition is a key equality and at least one compared value changes with the loop, such as `row.model === model && row.pad === pad`. The lookup stays unreported when a condition is a range check, a computed check, an `||` in a positive predicate, or a comparison with a literal such as `row.kind === \"text\"`.",
    "A lookup in an array that the loop pushes to gets its own message, because an index built before the loop would go stale. This includes a named `reduce` accumulator. Growing arrays stay unreported when capped to 8 elements or fewer by an early-exit guard (`if (arr.length >= K) break`), an inline length guard (`arr.length < K && ...` with every `push` also guarded), or a fresh local array where every `push` deduplicates on a key whose TypeScript type has at most 8 literal values. A lookup also stays unreported when its key never changes, or when the loop removes, moves or replaces elements.",
    "Small static arrays, fixed-length tuples, `Set`/`Map` literals, and `Object.keys`/`values`/`entries` objects (8 elements or fewer, including spreads, non-expanding transforms, forward-referenced module constants, and total pushed elements), `for` loops whose unmodified counter counts up to 8 iterations or fewer, arrays created or reassigned inside the loop body, lookups followed unconditionally by loop exit (unless enclosed by an outer unbounded loop), test files, and generated files are excluded. A small inner loop does not hide an enclosing unbounded outer loop over the same outer receiver.",
    "A list imported from another module counts as small when it is a `const` with 1 to 8 elements written out, no spread, and no `push`, `unshift` or `splice` in its own module or the importing one; a third module that changes it is not seen. A list whose element type has at most 8 literals, such as `readonly Plan[]`, counts as small too, except for lookups that look for repeats (`.filter()`, `.lastIndexOf()`, `.findLast()`, `.findLastIndex()`) and for a column taken directly with `.map()` or `.flatMap()`.",
    "The autofix covers `.includes()` on a named array inside an inline callback of an array method when only reads run between the new `Set` and the last lookup. Lookups inside loops or nested callbacks, `Object.keys(obj)` receivers, narrowed or reassigned arrays, and statements that call other functions first need a manual change.",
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
    {
      id: "changing-lookup-before",
      scenarioId: "changing-lookup",
      title: "Every row searches the list that the loop is building",
      outcome: "match",
      files: [
        {
          path: "src/totals.ts",
          source:
            "interface Sale { sku: string; cents: number }\n" +
            "\n" +
            "export function totals(sales: readonly Sale[]): Sale[] {\n" +
            "  const result: Sale[] = [];\n" +
            "  for (const { sku, cents } of sales) {\n" +
            "    const known = result.find((row) => row.sku === sku);\n" +
            "    if (known) known.cents += cents;\n" +
            "    else result.push({ sku, cents });\n" +
            "  }\n" +
            "  return result;\n" +
            "}\n",
        },
      ],
      focusPath: "src/totals.ts",
      expectedCount: 1,
    },
    {
      id: "changing-lookup-after",
      scenarioId: "changing-lookup",
      title: "A Map finds each row and keeps the order",
      outcome: "no-match",
      files: [
        {
          path: "src/totals.ts",
          source:
            "interface Sale { sku: string; cents: number }\n" +
            "\n" +
            "export function totals(sales: readonly Sale[]): Sale[] {\n" +
            "  const bySku = new Map<string, Sale>();\n" +
            "  for (const { sku, cents } of sales) {\n" +
            "    const known = bySku.get(sku);\n" +
            "    if (known) known.cents += cents;\n" +
            "    else bySku.set(sku, { sku, cents });\n" +
            "  }\n" +
            "  return [...bySku.values()];\n" +
            "}\n",
        },
      ],
      focusPath: "src/totals.ts",
      expectedCount: 0,
    },
    {
      id: "object-keys-lookup-before",
      scenarioId: "object-keys-lookup",
      title: "Object.keys(obj).includes() allocates and scans on every iteration",
      outcome: "match",
      files: [
        {
          path: "src/keys.ts",
          source:
            "export function knownKeys(keys: readonly string[], config: Readonly<Record<string, unknown>>): string[] {\n" +
            "  return keys.filter((key) => Object.keys(config).includes(key));\n" +
            "}\n",
        },
      ],
      focusPath: "src/keys.ts",
      expectedCount: 1,
    },
    {
      id: "object-keys-lookup-after",
      scenarioId: "object-keys-lookup",
      title: "Object.hasOwn() checks own keys in O(1)",
      outcome: "no-match",
      files: [
        {
          path: "src/keys.ts",
          source:
            "export function knownKeys(keys: readonly string[], config: Readonly<Record<string, unknown>>): string[] {\n" +
            "  return keys.filter((key) => Object.hasOwn(config, key));\n" +
            "}\n",
        },
      ],
      focusPath: "src/keys.ts",
      expectedCount: 0,
    },
  ],
} as const satisfies RuleDocumentation;
