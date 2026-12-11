/** @fileoverview no-deprecated-zod-v3-api — documentation and executable examples for `@sarj/no-deprecated-zod-v3-api`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_DEPRECATED_ZOD_V3_API_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use Zod v4 native top-level formats, object factories, `.min(1)`, and `error` instead of deprecated Zod v3 APIs.",
  rationale:
    "Zod v4 deprecates chained string format helpers (`z.string().email()`, `.url()`, `.uuid()`, `.datetime()`), object mode modifiers (`.strict()`, `.passthrough()`, `.merge()`), `.nonempty()`, and `errorMap` in favor of tree-shakeable top-level formats and unified error options.",
  remediation:
    "Replace chained string formats with `z.email()`, `z.url()`, `z.uuid()`, or `z.iso.datetime()`, replace `.strict()`/`.passthrough()`/`.merge()` with `z.strictObject()`/`z.looseObject()`/`.extend(...)`, use `.min(1)` instead of `.nonempty()`, and pass `error` instead of `errorMap`.",
  category: "maintainability",
  limitations: [
    "Inspects verified Zod schema chains constructed from an imported `zod` binding.",
    "Non-Zod calls sharing method names such as `.strict()`, `.merge()`, or `.url()` are ignored.",
    "Test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "deprecated-zod-v3-chain",
      title: "Deprecated Zod v3 chained format and strict modifier",
      outcome: "match",
      files: [
        {
          path: "src/user.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const UserSchema = z.object({ id: z.string().uuid() }).strict();\n",
        },
      ],
      focusPath: "src/user.ts",
      expectedCount: 2,
      public: true,
    },
    {
      id: "native-zod-v4-schema",
      title: "Native Zod v4 top-level format and strictObject factory",
      outcome: "no-match",
      files: [
        {
          path: "src/user.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const UserSchema = z.strictObject({ id: z.uuid() });\n",
        },
      ],
      focusPath: "src/user.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
