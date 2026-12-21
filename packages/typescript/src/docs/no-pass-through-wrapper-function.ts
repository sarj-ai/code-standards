/** @fileoverview no-pass-through-wrapper-function — the documentation and executable examples of `@sarj/no-pass-through-wrapper-function`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_PASS_THROUGH_WRAPPER_FUNCTION_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Avoid pass-through wrapper functions that only forward arguments to a single call.",
  rationale: "Wrapper functions that forward their parameters unchanged to another function add boilerplate, stack frames, and indirection without transforming inputs, narrowing behavior, or adding error handling.",
  remediation: "Preserve the wrapper's signature and behavior, including argument counts and receiver binding, when calling the target directly or moving a private implementation into the exported function.",
  category: "maintainability",
  limitations: [
    "Reports named function declarations and variable-bound functions whose body returns a single direct identifier call with the same parameters in the same order.",
    "Exempts class methods, object methods, anonymous callbacks, async/generator functions, generic functions, overloaded function declarations, member calls that preserve `this`, tests, and generated files.",
    "Exempts self-calls, calls to parameters, and TypeScript assertions or constraints around the callee or returned call.",
  ],
  examples: [
    {
      id: "transforms-argument",
      title: "Transform inputs or handle errors in a helper",
      outcome: "no-match",
      files: [{ path: "src/users.ts", source: "import { fetchUser } from './api';\nexport const getActiveUser = (id: string) => fetchUser(id, { activeOnly: true });\n" }],
      focusPath: "src/users.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "pure-forwarding",
      title: "Do not wrap a function only to forward identical parameters",
      outcome: "match",
      files: [{ path: "src/users.ts", source: "import { fetchUser } from './api';\nexport const getUser = (id: string) => fetchUser(id);\n" }],
      focusPath: "src/users.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
