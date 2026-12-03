/** @fileoverview no-default-on-nullable-override — the documentation and executable examples of `@sarj/no-default-on-nullable-override`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_DEFAULT_ON_NULLABLE_OVERRIDE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use .nullish() instead of .nullable().default() on override fields.",
  rationale:
    "For an override, a missing key means inherit and null means clear. A default on a nullable override fills the missing key, so a partial update silently replaces the inherited value.",
  remediation: "Declare the field with `.nullish()` and resolve the effective value where it is read.",
  category: "correctness",
  requiresTypeInformation: false,
  runtimeImports: ["zod"],
  limitations: [
    "Only files that import zod are checked. A `.default()` call whose receiver chain includes `.nullable()` is reported when the owning property or variable name matches `overrideNames` (default `override` or `inherit`, case-insensitive).",
    "Schemas built in another module and chained here only through an imported name are matched by the name of the owning property in this file.",
  ],
  examples: [
    {
      id: "nullish-override",
      title: "Keep inherit and clear apart",
      outcome: "no-match",
      files: [{ path: "src/schema.ts", source: "import { z } from \"zod\";\n\nexport const Patch = z.object({ timeoutOverride: z.number().nullish() });\n" }],
      focusPath: "src/schema.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "default-on-override",
      title: "Default a nullable override",
      outcome: "match",
      files: [{ path: "src/schema.ts", source: "import { z } from \"zod\";\n\nexport const Patch = z.object({ timeoutOverride: z.number().nullable().default(30) });\n" }],
      focusPath: "src/schema.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
