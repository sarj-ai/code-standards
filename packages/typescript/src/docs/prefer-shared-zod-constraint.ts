/** @fileoverview prefer-shared-zod-constraint — the documentation and executable examples of `@sarj/prefer-shared-zod-constraint`. */

import type { RuleDocumentation } from "../documentation.js";
import { SHOP_MANIFEST } from "./_shop-manifest.js";

const HASH_LINE = "const Sha256Schema = z.string().regex(/^[a-f0-9]{64}$/u);\n";

export const PREFER_SHARED_ZOD_CONSTRAINT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Name and reuse repeated constrained primitive Zod schemas instead of copying constraints inline or across modules.",
  rationale:
    "Copying the same regex, numeric interval, piped schema, or custom-message constraint across fields or modules hides one domain contract in several places so updates silently drift.",
  remediation:
    "Declare one module-level schema (exported from a shared module when multiple files need it) and reuse it with field-level `.optional()` or `.nullable()` wrappers as needed.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Within one module, inspects three or more inline copies of the same constrained primitive Zod schema (regex, pipe, two or more constraints, custom validation message of at least 8 characters, or a constant/import-bound constraint), or an inline copy that bypasses an earlier unshadowed module-level schema for a domain-distinctive constraint.",
    "Across modules under the same nearest package.json, only inspects high-specificity constraints: non-stateful regex patterns of at least 10 characters, constraints referencing an imported binding, or custom validation messages of at least 8 characters. When exactly one file exports a canonical schema without trailing field wrappers, only copies in other files are reported.",
    "Stock non-empty string schemas (owned by `prefer-shared-nonempty-string-schema`), bare zero-argument checks (`nonnegative()`, `positive()`, `trim()`), single-sided stock integer lower bounds (`min(0)`, `min(1)`), `.brand()` chains (owned by `no-redeclared-zod-brand`), dynamic refinements/transforms (`.refine()`, `.superRefine()`, `.transform()`), stateful regexes (`/g`, `/y`), tests, stories, and generated files are excluded.",
  ],
  examples: [
    {
      id: "named-inline-constraint",
      title: "Reuse one module-level constrained schema",
      outcome: "no-match",
      files: [
        {
          path: "src/metrics.ts",
          source:
            "import { z } from 'zod';\nconst UnitScoreSchema = z.number().min(0).max(1);\nexport const MetricsSchema = z.object({\n  precision: UnitScoreSchema,\n  recall: UnitScoreSchema,\n  f1: UnitScoreSchema.nullable(),\n});\n",
        },
      ],
      focusPath: "src/metrics.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "repeated-inline-constraint",
      title: "Do not repeat constrained primitive schemas inline",
      outcome: "match",
      files: [
        {
          path: "src/metrics.ts",
          source:
            "import { z } from 'zod';\nexport const MetricsSchema = z.object({\n  precision: z.number().min(0).max(1),\n  recall: z.number().min(0).max(1),\n  f1: z.number().min(0).max(1).nullable(),\n});\n",
        },
      ],
      focusPath: "src/metrics.ts",
      expectedCount: 3,
      public: true,
    },
    {
      id: "imported-package-constraint",
      scenarioId: "package",
      title: "Import a shared regex schema from one module",
      outcome: "no-match",
      files: [
        { path: "package.json", source: SHOP_MANIFEST },
        {
          path: "src/artifact.ts",
          source:
            "import { z } from 'zod';\nimport { Sha256Schema } from './hashes';\nexport const ArtifactSchema = z.object({ digest: Sha256Schema });\n",
        },
        { path: "src/hashes.ts", source: `import { z } from 'zod';\nexport ${HASH_LINE}` },
      ],
      focusPath: "src/artifact.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "duplicated-package-constraint",
      scenarioId: "package",
      title: "Do not copy a regex schema into another module",
      outcome: "match",
      files: [
        { path: "package.json", source: SHOP_MANIFEST },
        {
          path: "src/artifact.ts",
          source:
            "import { z } from 'zod';\nexport const ArtifactSchema = z.object({ digest: z.string().regex(/^[a-f0-9]{64}$/u) });\n",
        },
        { path: "src/hashes.ts", source: `import { z } from 'zod';\nexport ${HASH_LINE}` },
      ],
      focusPath: "src/artifact.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
