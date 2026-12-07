/** @fileoverview no-inline-zod-refinement — the documentation and executable examples of `@sarj/no-inline-zod-refinement`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_INLINE_ZOD_REFINEMENT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use declarative constraints or a named schema for inline Zod refinements.",
  rationale: "An anonymous refinement hides part of the field contract inside a callback that other schemas cannot reuse.",
  remediation: "Use a built-in constraint when it expresses the invariant. Extract a named schema for a remaining cross-field or custom check.",
  category: "maintainability",
  runtimeImports: ["zod"],
  limitations: [
    "Checks direct constructor chains used as object fields or array elements. Named module schemas and opaque imported schema receivers are outside its scope.",
    "A Zod check factory can declare an ordinary constraint, such as z.minLength. Callback checks and inline z.refine checks are covered.",
    "Function-local dependencies, localized construction, tests and generated files are excluded.",
  ],
  examples: [
    { id: "no-inline-zod-refinement-before", scenarioId: "no-inline-zod-refinement-contract", title: "Implicit validation contract", outcome: "match", files: [{ path: "src/schema.ts", source: "import { z } from 'zod';\nconst JobSchema = z.object({ label: z.string().refine((label) => label.trim().length > 0) });\n" }], focusPath: "src/schema.ts", expectedCount: 1, public: true },
    { id: "no-inline-zod-refinement-after", scenarioId: "no-inline-zod-refinement-contract", title: "Declared validation contract", outcome: "no-match", files: [{ path: "src/schema.ts", source: "import { z } from 'zod';\nconst NonBlankStringSchema = z.string().regex(/\\S/u);\nconst JobSchema = z.object({ label: NonBlankStringSchema });\n" }], focusPath: "src/schema.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
