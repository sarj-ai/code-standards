/** @fileoverview no-deprecated-zod-v3-api — documentation and executable examples for `@sarj/no-deprecated-zod-v3-api`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_DEPRECATED_ZOD_V3_API_DOCUMENTATION = {
  defaultLevel: "error",
  autofix: "safe",
  summary: "Use Zod v4 native top-level formats, `z.int()`, object factories, `.min(1)`, and `error` instead of deprecated Zod v3 APIs.",
  rationale:
    "Zod v4 deprecates chained string format helpers (`z.string().email()`, `.url()`, `.uuid()`, `.datetime()`, `.date()`, `.time()`, `.duration()`, `.ulid()`, `.cuid()`, `.cuid2()`, `.jwt()`, `.base64()`, `.base64url()`, `.guid()`, `.nanoid()`), `z.number().int()`, object mode modifiers (`.strict()`, `.passthrough()`, `.merge()`), `.nonempty()`, and `errorMap` in favor of tree-shakeable top-level formats, `z.int()`, and unified error options.",
  remediation:
    "Use Zod v4 top-level format and integer helpers. Direct factories such as `z.email()` and `z.int()` are appropriate when changing the concrete schema contract is acceptable; `z.string().check(z.email())` and `z.number().check(z.int())` retain the underlying schema and check-level error options. Replace `.strict()`/`.passthrough()`/`.merge()` with `z.strictObject()`/`z.looseObject()`/`.extend(...)`, use `.min(1)` instead of `.nonempty()`, and pass `error` instead of `errorMap`.",
  category: "maintainability",
  limitations: [
    "Inspects verified Zod schema chains constructed from an imported `zod` binding.",
    "Non-Zod calls sharing method names such as `.strict()`, `.merge()`, `.int()`, or `.url()` and `z.coerce.number().int()` are ignored.",
    "Autofixes apply only when the transformation is provably semantics-preserving (direct `z.string().<format>()`, `z.number().int()`, `z.object(...).strict()`/`.passthrough()`, and `z.string()...nonempty()`); `z.array(...).nonempty()` is reported without autofix because `.nonempty()` narrows to a non-empty tuple type.",
    "The mechanical format and integer fix uses the same `.check` operation and top-level constructor that the Zod v4 deprecated method delegates to. This preserves the concrete base schema type, downstream methods, and check-level error handling. Unverified MAC method migrations remain report-only.",
    "Top-level factory rewrites require a plain namespace identifier from `zod` (under the v4 migration policy) or `zod/v4`; explicit legacy and other subpath imports and TypeScript-wrapped receivers remain report-only for those rewrites.",
    "Object-mode rewrites require an unparenthesized base before the mode suffix; check rewrites require a direct method call and preserve the receiver.",
    "An object-mode fix composes independently fixable integer schemas on its direct literal fields (optionally followed by numeric literal min/max bounds) when these are the only fixable nested findings and their edits are disjoint. Files containing inline lint directives retain independent fixes so disabled diagnostics cannot be changed by an enclosing fix.",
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
            "export const UserSchema = z.strictObject({ id: z.string().check(z.uuid()), count: z.number().check(z.int()) });\n",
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
