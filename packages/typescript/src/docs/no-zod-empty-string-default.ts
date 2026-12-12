/** @fileoverview no-zod-empty-string-default — the documentation and executable examples of `@sarj/no-zod-empty-string-default`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_ZOD_EMPTY_STRING_DEFAULT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Avoid empty-string defaults on Zod string schemas; model absence with optional() or nullable().",
  rationale:
    "Defaulting a missing string field to `\"\"` erases the distinction between an omitted value and an empty value, forcing downstream callers to inspect empty-string sentinels instead of checking `undefined` or `null`.",
  remediation:
    "Drop `.default(\"\")` and declare the field `.optional()` or `.nullable()`, or provide a meaningful non-empty domain default.",
  category: "correctness",
  runtimeImports: ["zod"],
  limitations: [
    "Checks `.default(\"\")` and `.default('')` on direct `z.string()` and `z.coerce.string()` schema chains imported from `zod`.",
    "Non-empty defaults, transformed/piped chains, test files, and generated files are excluded.",
  ],
  examples: [
    {
      id: "empty-string-default-before",
      scenarioId: "empty-string-default",
      title: "Empty string default hides absence",
      outcome: "match",
      files: [
        {
          path: "src/config.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const ConfigSchema = z.object({ webhookSecret: z.string().optional().default('') });\n",
        },
      ],
      focusPath: "src/config.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "empty-string-default-after",
      scenarioId: "empty-string-default",
      title: "Explicit optional string preserves absence",
      outcome: "no-match",
      files: [
        {
          path: "src/config.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const ConfigSchema = z.object({ webhookSecret: z.string().min(1).optional() });\n",
        },
      ],
      focusPath: "src/config.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
