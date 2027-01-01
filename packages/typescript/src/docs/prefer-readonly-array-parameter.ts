/** @fileoverview prefer-readonly-array-parameter — Document when an array parameter can be readonly. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_READONLY_ARRAY_PARAMETER_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Declare array parameters readonly when the function only reads them.",
  rationale: "A mutable `T[]` parameter claims permission to sort, splice or push into the caller's array and rejects callers that hold `readonly T[]` or `as const` data. A readonly parameter states that the function only reads its input and lets the compiler catch a later in-place mutation.",
  remediation: "Declare the parameter `readonly T[]`. Copy before sorting or reversing (`toSorted`, `toReversed`) instead of widening the parameter back.",
  category: "correctness",
  autofix: "safe",
  limitations: [
    "Checks function declarations, function expressions and arrow functions with a body whose identifier parameter is annotated `T[]` directly or as the only array in a union with null or undefined. Rest parameters, `Array<T>` annotations, destructured parameters and function type signatures are not checked.",
    "Every value reference must be a length or index read, a call of a non-mutating array method, a for-of source, an array spread, an array destructuring source, a test, an equality comparison, an untagged template literal part, an argument of an unshadowed `new Set`, `new Map`, `Array.from`, `Array.isArray`, `JSON.stringify` or `Object.entries/keys/values`, the first argument of a parse method on a same-file `z.array(…)` schema or a named schema import called `*Schema` or `Z*`, or the argument list of a named `node:child_process` import. An imported schema is trusted by name, so a parameter can still be reported when that schema returns its input unchanged, as `z.custom<T[]>()` does. A `??`, `||`, `&&` or ternary that evaluates to the array counts as a read when its own result is only read. Any other use, such as returning the parameter, storing it or passing it to another function, skips the parameter because that callee may require a mutable array.",
    "A parameter passed to `Array.isArray` is reported without a fix, because that check turns a readonly array into `any[]`. So is a callback whose type a sibling callback in the same call may infer.",
    "Readonly is shallow: writing fields of the elements stays allowed. Generated, test, JavaScript and declaration files are skipped.",
  ],
  examples: [
    {
      id: "read-only-lines",
      title: "Declare a read-only line list readonly",
      outcome: "match",
      files: [{ path: "src/pricing.ts", source: "export type Line = { readonly price: number | null };\nexport function hasUnpriced(lines: Line[]): boolean {\n  return lines.some((line) => line.price === null);\n}\n" }],
      fixedFiles: [{ path: "src/pricing.ts", source: "export type Line = { readonly price: number | null };\nexport function hasUnpriced(lines: readonly Line[]): boolean {\n  return lines.some((line) => line.price === null);\n}\n" }],
      focusPath: "src/pricing.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "appending-lines",
      title: "Keep a parameter the function appends to",
      outcome: "no-match",
      files: [{ path: "src/pricing.ts", source: "export type Line = { readonly price: number | null };\nexport function addFree(lines: Line[]): void {\n  lines.push({ price: 0 });\n}\n" }],
      focusPath: "src/pricing.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
