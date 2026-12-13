/** @fileoverview no-zod-empty-string-default — the documentation and executable examples of `@sarj/no-zod-empty-string-default`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_ZOD_EMPTY_STRING_DEFAULT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Avoid empty-string defaults on Zod string schemas; model absence with optional() or nullable().",
  rationale:
    "Defaulting a missing string field to `\"\"` erases the distinction between an omitted value and an empty value, forcing downstream callers to inspect empty-string sentinels instead of checking `undefined` or `null`. On Zod 4 string formats such as `z.email()`, `.default(\"\")` is worse: the default skips validation, so the parsed value is an empty string the schema itself rejects.",
  remediation:
    "Drop `.default(\"\")` and declare the field `.optional()` or `.nullable()`, or provide a meaningful non-empty domain default.",
  category: "correctness",
  runtimeImports: ["zod"],
  limitations: [
    "Checks `.default(\"\")`, `.default('')`, and empty template defaults on `z.string()`, `z.coerce.string()`, and the Zod 4 string formats `z.email()`, `z.url()`, `z.httpUrl()`, `z.uuid()`, and `z.iso.date()`/`datetime()`/`time()`/`duration()` schema chains imported from `zod`.",
    "A default whose result is consumed by a later `.transform()` or `.pipe()`, or whose chain declares `\"\"` legal with a `.regex()` literal that matches the empty string, is not reported because the empty string is not an absence sentinel there.",
    "Non-empty defaults, chains transformed or piped before the default, `z.union([z.literal(''), ...])` schemas that list the empty string explicitly, named schema references, test files, and generated files are excluded.",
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
    {
      id: "empty-format-default-before",
      scenarioId: "empty-format-default",
      title: "Empty default on a string format skips validation",
      outcome: "match",
      files: [
        {
          path: "src/env.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const EnvSchema = z.object({ ADMIN_EMAIL: z.email().optional().default('') });\n",
        },
      ],
      focusPath: "src/env.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "empty-format-default-after",
      scenarioId: "empty-format-default",
      title: "Optional email format keeps absence explicit",
      outcome: "no-match",
      files: [
        {
          path: "src/env.ts",
          source: "import { z } from 'zod';\n" + "export const EnvSchema = z.object({ ADMIN_EMAIL: z.email().optional() });\n",
        },
      ],
      focusPath: "src/env.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
