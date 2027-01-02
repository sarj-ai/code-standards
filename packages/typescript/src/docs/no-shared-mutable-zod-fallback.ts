/** @fileoverview no-shared-mutable-zod-fallback — the documentation and executable examples of `@sarj/no-shared-mutable-zod-fallback`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SHARED_MUTABLE_ZOD_FALLBACK_DOCUMENTATION = {
  defaultLevel: "warning",
  summary:
    "Pass a factory function to Zod catch and nested or uncloned default fallbacks so parses do not share mutable state.",
  rationale:
    "In Zod 4, `.catch(value)` and `z.catch(schema, value)` wrap non-function values without cloning, so every failed parse returns the exact same mutable array, object, `Date`, `Map`, `Set`, `URL`, `URLSearchParams`, `RegExp`, `Headers`, `FormData`, `Error`, or binary buffer reference. `.default(value)` and `z._default(schema, value)` only shallow-clone top-level plain objects, arrays, `Map`s, and `Set`s, leaving nested mutable containers and uncloned instances shared across parses. Mutating one parsed result silently corrupts fallbacks observed by subsequent parses.",
  remediation:
    "Pass a zero-argument factory function that allocates a fresh value on each parse, such as `() => []`, `() => ({ items: [] })`, or `() => new Date(0)`. When TypeScript widens tuples or literal-union fields inside a factory, annotate the factory return type or literal fields explicitly. For catch factories, allocate fresh containers inside the callback rather than returning a captured outer mutable binding. No autofix is offered because wrapping non-empty object or tuple literals in an arrow function can widen literal types and fail `tsc`.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Analyzes imports from `zod`, `zod/v4`, `zod/mini`, `zod/v4/mini`, `zod/v4-mini`, and `z` re-exported from `@hono/zod-openapi` (including `import { default as z }`, local aliases, and destructured factories); explicit `zod/v3` imports abstain.",
    "Handles `.catch(value)`, `z.catch(schema, value)`, aliased `catch` from `zod/mini`, `.default(value)`, `z._default(schema, value)`, and `_default(schema, value)` along with bounded local `const` and never-reassigned `let` schema/value aliases, local schema dictionaries and helpers, spreads, `Array.from`/`Object.fromEntries`/`Object.assign`/`structuredClone`, logical/conditional expressions, and inline or named local catch factories (including multi-return callbacks).",
    "Skips flat top-level `.default([])`, `.default({ a: 1 })`, `.default(new Map([[\"a\", 1]]))`, and `.default(new Set([\"a\"]))` because Zod 4 shallow-clones them; skips `.prefault(...)` because it re-runs the inner schema; skips `.default(() => ...)` because `@sarj/no-shared-mutable-zod-default` owns default factories.",
    "Skips non-Zod `.catch(...)` and `.default(...)` calls (such as Promises or CLI builders), opaque or dynamic expressions whose mutability is unknown, generated files, files invoking global `eval(...)`/`Function(...)` or mutating the Zod namespace, non-identity `.transform()`/`.pipe()`/`.overwrite()` suffixes, and immediate inline `.parse()` calls that do not capture outer mutable bindings.",
    "Unconditional `Object.freeze(...)` in the declaration's block (with no intervening early exit) and `.readonly()` protect flat primitive arrays, plain objects, `RegExp`, and `Error` instances; conditional `Object.freeze(...)`, nested unfrozen mutable children, and built-in instances whose internal slots remain mutable (`Date`, `Map`, `Set`, `URL`, `URLSearchParams`, `Headers`, `FormData`, typed arrays, and buffers) are still reported unless an opaque helper call or nested freeze causes conservative abstention.",
  ],
  references: [
    "https://zod.dev/api#default",
    "https://zod.dev/api#catch",
  ],
  examples: [
    {
      id: "catch-shared-array",
      scenarioId: "catch-fallback",
      title: "A literal array passed to .catch() is reused across failed parses",
      outcome: "match",
      files: [{
        path: "src/tags.ts",
        source: 'import { z } from "zod";\n\nexport const TagsSchema = z.array(z.string()).catch([]);\n',
      }],
      focusPath: "src/tags.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "catch-factory-array",
      scenarioId: "catch-fallback",
      title: "A factory passed to .catch() returns a fresh array per failed parse",
      outcome: "no-match",
      files: [{
        path: "src/tags.ts",
        source: 'import { z } from "zod";\n\nexport const TagsSchema = z.array(z.string()).catch(() => []);\n',
      }],
      focusPath: "src/tags.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "default-nested-mutable",
      scenarioId: "default-nested",
      title: "A nested array inside .default() survives Zod 4 shallow cloning",
      outcome: "match",
      files: [{
        path: "src/filter.ts",
        source: 'import { z } from "zod";\n\nexport const FilterSchema = z.object({ tags: z.array(z.string()) }).default({ tags: [] });\n',
      }],
      focusPath: "src/filter.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "default-nested-factory",
      scenarioId: "default-nested",
      title: "A factory allocates both the object and its nested array per parse",
      outcome: "no-match",
      files: [{
        path: "src/filter.ts",
        source: 'import { z } from "zod";\n\nexport const FilterSchema = z.object({ tags: z.array(z.string()) }).default(() => ({ tags: [] }));\n',
      }],
      focusPath: "src/filter.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "default-uncloned-date",
      scenarioId: "default-uncloned",
      title: "A Date passed to .default() is not cloned by Zod 4",
      outcome: "match",
      files: [{
        path: "src/timestamp.ts",
        source: 'import { z } from "zod";\n\nexport const CreatedAtSchema = z.date().default(new Date(0));\n',
      }],
      focusPath: "src/timestamp.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "default-factory-date",
      scenarioId: "default-uncloned",
      title: "A factory creates a fresh Date instance per parse",
      outcome: "no-match",
      files: [{
        path: "src/timestamp.ts",
        source: 'import { z } from "zod";\n\nexport const CreatedAtSchema = z.date().default(() => new Date(0));\n',
      }],
      focusPath: "src/timestamp.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
