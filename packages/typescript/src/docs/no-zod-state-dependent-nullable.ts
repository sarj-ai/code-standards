/** @fileoverview no-zod-state-dependent-nullable — the documentation and executable examples of `@sarj/no-zod-state-dependent-nullable`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_ZOD_STATE_DEPENDENT_NULLABLE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Model a tag-dependent optional or nullable Zod object field as a discriminated union.",
  rationale:
    "A refinement such as `value.status === 'failed' ? value.failureCode !== null : value.failureCode === null` rejects inconsistent combinations at runtime, but `z.infer` still leaves `failureCode` nullable in every branch. Producers can construct invalid combinations without a type error, and readers must re-check nullability after narrowing `status`.",
  remediation:
    "Replace the flat object and refinement with `z.discriminatedUnion` (or `z.union` when a tag is open-ended) where each variant uses `z.literal(...)` for its tag and declares only the fields valid in that state—narrowing required fields to non-nullable and absent fields to `z.null()` or omitting them.",
  category: "correctness",
  runtimeImports: ["zod"],
  limitations: [
    "Checks `.refine(callback)` and `.superRefine(callback)` on `z.object`/`z.strictObject`/`z.looseObject` chains, directly or through same-file `const` bindings, with only `strict`, `strip`, `passthrough`, `loose`, `catchall`, `refine`, `superRefine`, `check`, `describe`, `meta`, `readonly`, `extend`, `safeExtend`, `partial` or `required` between them. Imported schemas and named callbacks are not resolved.",
    "Reports when a required top-level conjunct of `.refine`, or a top-level `if (...) { ctx.addIssue(...); }` branch of `.superRefine`, couples at least one non-absentable tag field (compared to a literal or conditional literal expression via `===`/`!==`/`.includes(...)`, or a `z.boolean()` field) to the presence or absence of at least one nullable or optional field (including `.nullable().default(...)` and `.partial()` fields, while `.optional().default(nonUndefined)` and `.optional().nonoptional()` are non-absentable).",
    "Same-body `const` boolean formulas and arrays of absentable fields checked with `.some`/`.every` are followed; helper function calls, value comparisons (`low <= high`) and nested field accesses are silent unless an independent top-level `&&` conjunct (in `.refine`) or `||` disjunct (in `.superRefine`) is itself a tag-presence constraint.",
    "Schemas used directly as options of a same-file `z.discriminatedUnion`, test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "tag-dependent-nullable-refinement",
      scenarioId: "status-failure-code",
      title: "A refinement hides a status-dependent nullable field from the inferred type",
      outcome: "match",
      files: [
        {
          path: "src/job-status.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const JobStatusSchema = z\n" +
            "  .strictObject({\n" +
            "    status: z.enum(['pending', 'succeeded', 'failed']),\n" +
            "    failureCode: z.enum(['timeout', 'conflict']).nullable(),\n" +
            "  })\n" +
            "  .refine(\n" +
            "    (job) => (job.status === 'failed' ? job.failureCode !== null : job.failureCode === null),\n" +
            "    'failureCode is present only when status is failed',\n" +
            "  );\n",
        },
      ],
      focusPath: "src/job-status.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "discriminated-union-variants",
      scenarioId: "status-failure-code",
      title: "A discriminated union makes failureCode non-nullable only in the failed variant",
      outcome: "no-match",
      files: [
        {
          path: "src/job-status.ts",
          source:
            "import { z } from 'zod';\n" +
            "export const JobStatusSchema = z.discriminatedUnion('status', [\n" +
            "  z.strictObject({ status: z.literal('pending'), failureCode: z.null() }),\n" +
            "  z.strictObject({ status: z.literal('succeeded'), failureCode: z.null() }),\n" +
            "  z.strictObject({ status: z.literal('failed'), failureCode: z.enum(['timeout', 'conflict']) }),\n" +
            "]);\n",
        },
      ],
      focusPath: "src/job-status.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
