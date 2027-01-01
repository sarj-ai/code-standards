/** @fileoverview no-deprecated-zod-v3-api — documentation and executable examples for `@sarj/no-deprecated-zod-v3-api`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_DEPRECATED_ZOD_V3_API_DOCUMENTATION = {
  defaultLevel: "error",
  autofix: "safe",
  summary: "Use Zod v4 native top-level formats, `z.int()`, object factories, `.min(1)`, and `error` instead of deprecated Zod v3 APIs.",
  rationale:
    "Zod v4 deprecates chained string format helpers (`z.string().email()`, `.url()`, `.uuid()`, `.datetime()`, `.date()`, `.time()`, `.duration()`, `.ulid()`, `.cuid()`, `.cuid2()`, `.jwt()`, `.base64()`, `.base64url()`, `.guid()`, `.nanoid()`), `z.number().int()`, object mode modifiers (`.strict()`, `.passthrough()`, `.merge()`), `.nonempty()`, and `errorMap` in favor of tree-shakeable top-level formats, `z.int()`, and unified error options.",
  remediation:
    "Replace chained string formats with `z.email()`, `z.url()`, `z.uuid()`, `z.iso.datetime()`, or their sibling Zod v4 top-level helpers, replace `z.number().int()` with `z.number().check(z.int())` to preserve the numeric schema and its error callback context, replace `.strict()`/`.passthrough()`/`.merge()` with `z.strictObject()`/`z.looseObject()`/`.extend(...)`, use `.min(1)` instead of `.nonempty()`, and pass `error` instead of `errorMap`.",
  category: "maintainability",
  limitations: [
    "Inspects verified Zod schema chains constructed from an imported `zod` binding.",
    "Non-Zod calls sharing method names such as `.strict()`, `.merge()`, `.int()`, or `.url()` and `z.coerce.number().int()` are ignored.",
    "Autofixes apply only when the transformation is provably semantics-preserving (direct `z.string().<format>()`, `z.number().int()`, `z.object(...).strict()`/`.passthrough()`, and `.nonempty()` on `z.string()` and `z.array(...)`, which Zod v4 defines as `.min(1)`). A string format stays when the schema, or the object that holds it, reaches a type annotation, a return or a plain function call, which may expect a `ZodString`.",
    "Schemas built from a `zod/v3` import are skipped, because that entry point has no v4 replacements.",
    "Test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "deprecated-zod-v3-chain",
      title: "Deprecated Zod v3 chained format, integer helper, and strict modifier",
      outcome: "match",
      files: [
        {
          path: "src/user.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const UserSchema = z.object({ id: z.string().uuid(), count: z.number().int() }).strict();\n",
        },
      ],
      fixedFiles: [
        {
          path: "src/user.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const UserSchema = z.strictObject({ id: z.uuid(), count: z.number().check(z.int()) });\n",
        },
      ],
      focusPath: "src/user.ts",
      expectedCount: 3,
      public: true,
    },
    {
      id: "native-zod-v4-schema",
      title: "Native Zod v4 top-level format, z.int(), and strictObject factory",
      outcome: "no-match",
      files: [
        {
          path: "src/user.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const UserSchema = z.strictObject({ id: z.uuid(), count: z.int() });\n",
        },
      ],
      focusPath: "src/user.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
