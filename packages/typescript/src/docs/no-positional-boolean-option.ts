/** @fileoverview no-positional-boolean-option — the documentation and executable examples of `@sarj/no-positional-boolean-option`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_POSITIONAL_BOOLEAN_OPTION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Name defaulted boolean options at local call sites.",
  rationale: "A positional true or false can change a branch without saying which option it controls. A named field keeps that choice visible when reading the call.",
  remediation: "Move the flag into an options object and update callers together. Keep the same default. Check external contracts before changing a public signature.",
  category: "maintainability",
  autofix: "safe",
  limitations: [
    "Reports the first literal call per function when a noninitial parameter defaults to true or false and controls an if, conditional expression or short-circuit branch. Storing or forwarding the value alone does not trigger this rule. Boolean data that also controls a branch, such as a bit being encoded, can still trigger a warning.",
    "Checks direct calls to same-file declarations and unannotated const functions. Skips tests, generated files, overloaded functions, reassigned flags, callbacks passed as values, multiple boolean parameters and single-statement action selectors covered by related rules.",
    "The fix groups all arguments for private TypeScript functions with explicit return types when only the flag has a default, other parameters are required and every call supplies simple arguments, with no comments in the calls. Files containing parameter documentation, Unicode escapes or eval are left unchanged. Exports, omitted arguments, complex signatures and other uses require manual review.",
  ],
  examples: [
    {
      id: "positional-trim",
      scenarioId: "trim-quill",
      title: "A boolean changes how the quill is cut",
      outcome: "match",
      files: [{
        path: "quill.ts",
        source: "function cutQuill(stem: number, bevelTip = false): number { return bevelTip ? stem - 2 : stem; }\nexport const nib = cutQuill(8, true);",
      }],
      fixedFiles: [{
        path: "quill.ts",
        source: "function cutQuill({ stem, bevelTip = false }: { stem: number; bevelTip?: boolean | undefined }): number { return bevelTip ? stem - 2 : stem; }\nexport const nib = cutQuill({ stem: 8, bevelTip: true });",
      }],
      focusPath: "quill.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "named-trim",
      scenarioId: "trim-quill",
      title: "Name the option when cutting the quill",
      outcome: "no-match",
      files: [{
        path: "quill.ts",
        source: "function cutQuill(stem: number, { bevelTip = false }: { bevelTip?: boolean } = {}): number { return bevelTip ? stem - 2 : stem; }\nexport const nib = cutQuill(8, { bevelTip: true });",
      }],
      focusPath: "quill.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
