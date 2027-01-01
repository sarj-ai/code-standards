/** @fileoverview no-map-has-then-get — documentation and executable examples for `@sarj/no-map-has-then-get`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_MAP_HAS_THEN_GET_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Read a collection entry once with get() and check the result instead of calling has() then get().",
  rationale:
    "Testing `map.has(key)` discards the looked-up entry and returns only a boolean, forcing a second `map.get(key)` lookup and an extra non-null assertion or fallback (`!`, `??`). Reading once with `get()` preserves the witness and lets TypeScript narrow the value directly.",
  remediation:
    "Call `const value = map.get(key)` once and branch on `value !== undefined` (or `value !== null` for `Headers`, `URLSearchParams`, and `FormData`).",
  category: "maintainability",
  autofix: "safe",
  limitations: [
    "Requires type-aware mode (`tsrs`) and inspects built-in `Map`, `ReadonlyMap`, `WeakMap`, `URLSearchParams`, `ReadonlyURLSearchParams`, `Headers`, and `FormData` receivers.",
    "Exempts `Map` and `WeakMap` whose value type allows `undefined` (including explicit `V | undefined` unions and unconstrained or undefined-allowing generic type parameters), because `get(key) === undefined` cannot distinguish an absent key from a stored `undefined`.",
    "Skips calls where the receiver or key has potential side effects or where an intervening `set`, `delete`, `clear`, or reassignment occurs before `get()`. Test files and generated files are excluded.",
    "Autofix rewrites single-condition ternaries (`map.has(k) ? map.get(k)! : fallback` and `!map.has(k) ? fallback : map.get(k)!`) and adjacent or `if`/`else` single-return guards (`if (!map.has(k)) return fallback; return map.get(k)!;` and `if (map.has(k)) { return map.get(k)!; } return fallback;`) into `map.get(k) ?? fallback`, preserving optional chaining and inserting parentheses where operator precedence requires them.",
    "Autofix also abstains when evaluating the receiver or key reads a property, because combining two evaluations could skip a getter invocation.",
    "Autofix abstains when evaluating the receiver or key could invoke an object conversion hook, a proxy's `has` trap, or `Symbol.hasInstance`. It uses operand types to prove that coercion is safe only when runtime module syntax or a top-level `use strict` directive establishes strict evaluation.",
    "Autofix abstains when a `Map`/`ReadonlyMap`/`WeakMap` value type allows `null` (or when `strictNullChecks` is disabled), when the positive branch is not a bare `get(k)!` non-null assertion, when compound conditions or extra statements are present, or when comments appear inside the replaced span.",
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
            "    return cache.get(key)!;\n" +
            "  }\n" +
            "  return null;\n" +
            "}\n",
        },
      ],
      fixedFiles: [
        {
          path: "src/cache.ts",
          source:
            "export function lookup(cache: ReadonlyMap<string, number>, key: string): number | null {\n" +
            "  return cache.get(key) ?? null;\n" +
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
