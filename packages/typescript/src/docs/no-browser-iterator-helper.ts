/** @fileoverview no-browser-iterator-helper — the documentation and executable examples of `@sarj/no-browser-iterator-helper`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_BROWSER_ITERATOR_HELPER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary:
    "Disallow ES2025 Iterator Helper methods and global `Iterator` calls in browser-executed code.",
  rationale:
    "ES2025 Iterator Helpers (`Iterator.from`, subclassing `Iterator`, and `Iterator.prototype.{toArray,map,filter,flatMap,take,drop,some,every,find,forEach,reduce}`) shipped in Safari 18.4, so Safari 18.0 through 18.3 (macOS and iOS) throw `TypeError: ... is not a function` or `ReferenceError: Iterator is not defined` in client code. `Iterator.concat` belongs to the later Iterator Sequencing proposal, is unsupported across all Safari 18.x versions, and is not yet Baseline Widely Available. Direct `new Iterator()` throws at runtime in browsers (`ReferenceError` in Safari 18.0–18.3 where `Iterator` is undefined, and `TypeError` in newer engines because `Iterator` is abstract).",
  remediation:
    "Replace `.toArray()` with `[...iter]` or `Array.from(iter)`. For `.map()`, `.filter()`, and `.reduce()`, materialize finite iterators with `[...iter]` or `Array.from(iter)` first, or iterate with `for...of`. For `.some()`, `.every()`, `.find()`, `.forEach()`, `.take()`, and `.drop()`, prefer a `for...of` loop (with an early exit or counter) to preserve short-circuiting. For `.flatMap()`, iterate with `for...of` or spread inner iterables because `Array.prototype.flatMap()` only flattens arrays. Replace `Iterator.from(x)` with `Array.from(x)` / `[...x]` (or a `.next()` loop for plain non-iterable iterators), `Iterator.concat(a, b)` with `[...a, ...b]` or sequential `for...of` loops, and `extends Iterator` / `new Iterator()` with a plain iterable (`[Symbol.iterator]()`) or generator function.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Only inspects files proven to execute in browsers: modules with a directive-prologue `\"use client\"`, modules importing client-only hooks from `\"react\"`, `\"react-dom\"`, or `\"next/navigation\"` (including namespace `React.<hook>` and destructured `const { useState } = React` usage), modules importing browser-only libraries (`react-hook-form`, `framer-motion`, `motion/react`, `@tanstack/react-query`), modules referencing unshadowed runtime DOM globals (excluding `typeof` checks, including `globalThis.<domGlobal>`), non-server/non-async-RSC frontend files under `/components/`, `/hooks/`, or `/client/`, non-minified scripts under `/public/`, and non-server/non-config modules in pure browser SPA packages (excluding hybrid fullstack/SSR or worker/server packages). Calls inside `if (typeof window === \"undefined\")` / `if (typeof document === \"undefined\")` server branches and feature-detection guards (`typeof Iterator !== \"undefined\"`, `typeof Iterator.from === \"function\"`, `\"from\" in Iterator`) are skipped.",
    "Reports each iterator helper chain once on the first unsupported helper call directly on the producer (for example, `.toArray()` on `.entries().toArray().map(...)` and `.filter()` on `.entries().filter(...).map(...).toArray()`), skips test/testing/generated files, static non-iterator receivers (`Object.keys(x)`), and custom non-generator `values`/`keys`/`entries`/`matchAll` definitions on local objects, classes (including static and inherited members), factories, `this.<prop>` initializers, and inline array/Promise return type annotations.",
    "Without type information, iterator objects returned from external helper functions or opaque parameters (other than built-in `.values()`, `.keys()`, `.entries()`, `[Symbol.iterator]()`, `[Symbol.matchAll]()`, `.matchAll()`, built-in `*.prototype.*.call`, local sync generator functions/methods, `Iterator.prototype.<helper>.{call,apply,bind}`, `Reflect.{apply,construct}`, and single-assignment local aliases/destructurings of those) are not tracked.",
    "Provides no autofix because replacing lazy iterator chains, `.flatMap()`, or `Iterator.from()` requires choosing between `[...iter]`, `Array.from()`, or a `for...of`/`.next()` loop while preserving optional chaining, short-circuiting, and custom iterator semantics.",
  ],
  references: [
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Iterator",
  ],
  examples: [
    {
      id: "iterator-helper-values-to-array",
      scenarioId: "iterator-helper-method",
      title: "Materialize built-in map iterators without Iterator.prototype helpers",
      outcome: "match",
      files: [
        {
          path: "src/components/items-panel.tsx",
          source:
            '"use client";\n\nexport function collectNames(byId: ReadonlyMap<string, string>): string[] {\n  return byId.values().filter((name) => name.length > 0).toArray();\n}\n',
        },
      ],
      focusPath: "src/components/items-panel.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "array-from-values",
      scenarioId: "iterator-helper-method",
      title: "Materialize built-in map iterators without Iterator.prototype helpers",
      outcome: "no-match",
      files: [
        {
          path: "src/components/items-panel.tsx",
          source:
            '"use client";\n\nexport function collectNames(byId: ReadonlyMap<string, string>): string[] {\n  return [...byId.values()].filter((name) => name.length > 0);\n}\n',
        },
      ],
      focusPath: "src/components/items-panel.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "global-iterator-from",
      scenarioId: "global-iterator-static",
      title: "Avoid global Iterator static helpers in browser components",
      outcome: "match",
      files: [
        {
          path: "src/components/tag-list.tsx",
          source:
            'import { useState } from "react";\n\nexport function useTagCount(tags: Iterable<string>): number {\n  const [limit] = useState(5);\n  return Iterator.from(tags).take(limit).toArray().length;\n}\n',
        },
      ],
      focusPath: "src/components/tag-list.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "array-from-iterable",
      scenarioId: "global-iterator-static",
      title: "Avoid global Iterator static helpers in browser components",
      outcome: "no-match",
      files: [
        {
          path: "src/components/tag-list.tsx",
          source:
            'import { useState } from "react";\n\nexport function useTagCount(tags: Iterable<string>): number {\n  const [limit] = useState(5);\n  return Array.from(tags).slice(0, limit).length;\n}\n',
        },
      ],
      focusPath: "src/components/tag-list.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
