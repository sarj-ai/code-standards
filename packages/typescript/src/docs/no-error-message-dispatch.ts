/** @fileoverview no-error-message-dispatch — documentation and executable examples for `@sarj/no-error-message-dispatch`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_ERROR_MESSAGE_DISPATCH_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Branch on structured error types or codes instead of matching substrings in error.message.",
  rationale:
    "Error message prose is uncontracted and can change across library versions, runtimes, or locales. Dispatching control flow on `err.message` via string search methods (`.includes()`, `.startsWith()`, `.endsWith()`, `.match()`, `.indexOf()`, `.lastIndexOf()`, `.search()`), `RegExp.test()`/`RegExp.exec()`, exact string equality, `switch (err.message)`, or static string collection lookups silently breaks when wording changes.",
  remediation:
    "Check a typed error subclass (`err instanceof NotFoundError`), a structured error `code` / HTTP status property, or a discriminated result union.",
  category: "correctness",
  limitations: [
    "Reports `.includes()`, `.startsWith()`, `.endsWith()`, `.match()`, `.indexOf()`, `.lastIndexOf()`, `.search()`, `RegExp.test()`, `RegExp.exec()`, non-empty string equality (`===`/`!==`/`==`/`!=`), `switch` statements with non-empty string `case`s, and static string literal array/`Set`/`Map` `.includes()`/`.has()`/`.get()` lookups against `<err>.message` or `String(<err>)`.",
    "Tracks single-assignment local aliases (including `{ message }` destructuring, conditional/nullish fallbacks, and `.toLowerCase()`/`.trim()` chains).",
    "Proves the error receiver either syntactically (`catch` parameter, polarity-checked `instanceof *Error` guards including early-return guards, or explicit built-in `Error` type annotations) or via type-aware `Error` subtype resolution (including unions, intersections, and constrained type parameters). `String(<err>)` needs the syntactic proof.",
    "Excludes emptiness checks (`err.message === \"\"`), dynamic runtime `Set`/`Map` deduplication or caches, test files, and generated files.",
  ],
  examples: [
    {
      id: "error-message-substring-branch",
      title: "Branching on substrings in error.message couples control flow to prose",
      outcome: "match",
      files: [
        {
          path: "src/errors.ts",
          source:
            "export function isNotFound(err: unknown): boolean {\n" +
            "  if (err instanceof Error && err.message.includes('404')) {\n" +
            "    return true;\n" +
            "  }\n" +
            "  return false;\n" +
            "}\n",
        },
      ],
      focusPath: "src/errors.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "structured-error-class-branch",
      title: "Branch on a typed error subclass instead of message prose",
      outcome: "no-match",
      files: [
        {
          path: "src/errors.ts",
          source:
            "export class NotFoundError extends Error {\n" +
            "  readonly code = 'NOT_FOUND' as const;\n" +
            "}\n" +
            "export function isNotFound(err: unknown): boolean {\n" +
            "  return err instanceof NotFoundError;\n" +
            "}\n",
        },
      ],
      focusPath: "src/errors.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
