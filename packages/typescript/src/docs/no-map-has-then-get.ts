/** @fileoverview no-map-has-then-get — documentation and executable examples for `@sarj/no-map-has-then-get`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_MAP_HAS_THEN_GET_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Read a collection entry once with get() and check the result instead of calling has() then get().",
  rationale:
    "Testing `map.has(key)` discards the looked-up entry and returns only a boolean, forcing a second `map.get(key)` lookup and an extra non-null assertion or fallback (`!`, `??`). Reading once with `get()` preserves the witness and lets TypeScript narrow the value directly.",
  remediation:
    "Call `const value = map.get(key)` once and branch on `value !== undefined` (or `value !== null` for `Headers`, `URLSearchParams`, and `FormData`).",
  category: "maintainability",
  limitations: [
    "Requires type-aware mode (`tsrs`) and inspects built-in `Map`, `ReadonlyMap`, `WeakMap`, `URLSearchParams`, `ReadonlyURLSearchParams`, `Headers`, and `FormData` receivers.",
    "Exempts `Map` and `WeakMap` whose value type allows `undefined` (including explicit `V | undefined` unions and unconstrained or undefined-allowing generic type parameters), because `get(key) === undefined` cannot distinguish an absent key from a stored `undefined`.",
    "Skips calls where the receiver or key has potential side effects or where an intervening `set`, `delete`, `clear`, or reassignment occurs before `get()`. Test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "has-then-get-double-lookup",
      title: "Calling has() before get() repeats the lookup and discards the value witness",
      outcome: "match",
      files: [
        {
          path: "src/cache.ts",
          source:
            "export function lookup(cache: ReadonlyMap<string, number>, key: string): number | null {\n" +
            "  if (cache.has(key)) {\n" +
            "    return cache.get(key) ?? null;\n" +
            "  }\n" +
            "  return null;\n" +
            "}\n",
        },
      ],
      focusPath: "src/cache.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "single-get-witness",
      title: "Read once with get() and narrow the returned value",
      outcome: "no-match",
      files: [
        {
          path: "src/cache.ts",
          source:
            "export function lookup(cache: ReadonlyMap<string, number>, key: string): number | null {\n" +
            "  const value = cache.get(key);\n" +
            "  return value === undefined ? null : value;\n" +
            "}\n",
        },
      ],
      focusPath: "src/cache.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
