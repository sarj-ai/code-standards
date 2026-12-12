/** @fileoverview no-error-message-dispatch — documentation and executable examples for `@sarj/no-error-message-dispatch`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_ERROR_MESSAGE_DISPATCH_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Branch on structured error types or codes instead of matching substrings in error.message.",
  rationale:
    "Error message prose is uncontracted and can change across library versions, runtimes, or locales. Dispatching control flow on `err.message.includes(...)`, `.startsWith(...)`, `.endsWith(...)`, `.match(...)`, or `RegExp.test(err.message)` silently breaks when wording changes.",
  remediation:
    "Check a typed error subclass (`err instanceof NotFoundError`), a structured error `code` / HTTP status property, or a discriminated result union.",
  category: "correctness",
  limitations: [
    "Reports `.includes()`, `.startsWith()`, `.endsWith()`, `.match()`, and `RegExp.test()` against `<err>.message` (including single-assignment local aliases and `.toLowerCase()`/`.trim()` chains) inside conditional branches, boolean returns, or boolean predicate variables.",
    "Proves the error receiver either syntactically (`catch` parameter or `instanceof *Error` guard) or via type-aware `Error` subtype resolution.",
    "Test files and generated files are excluded.",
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
