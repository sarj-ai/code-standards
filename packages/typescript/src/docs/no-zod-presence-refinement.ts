/** @fileoverview no-zod-presence-refinement — the documentation and executable examples of `@sarj/no-zod-presence-refinement`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_ZOD_PRESENCE_REFINEMENT_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Model a presence relation between optional Zod object fields as a union of the allowed shapes.",
  rationale:
    "A refinement such as `!(value.mood && value.voice)` rejects a combination of optional fields at runtime, but `z.infer` still yields `{ mood?: Mood; voice?: Voice }`. Producers can build the rejected value without a type error, and readers re-check which fields are set.",
  remediation:
    "Replace the refinement with a `z.union` (or `z.discriminatedUnion`) of object schemas, one per allowed combination, marking fields that must be absent with `z.undefined().optional()` so the inferred type excludes them. Keep the refinement's message as the union's `error` when callers show it.",
  category: "correctness",
  runtimeImports: ["zod"],
  limitations: [
    "Checks `.refine(callback)` and `.superRefine(callback)` on a `z.object`/`z.strictObject`/`z.looseObject` chain, directly or through same-file `const` bindings, with only `strict`, `strip`, `passthrough`, `loose`, `catchall`, `refine`, `superRefine`, `check`, `describe`, `meta`, `readonly`, `extend`, `safeExtend`, `partial` or `required` between them. Imported, picked or merged schemas and named callbacks are not resolved.",
    "A field counts when its parsed value remains optional or nullable (including `.nullable().default(...)` and `.partial()` fields, while `.optional().default(nonUndefined)` and `.optional().nonoptional()` are non-absentable). The predicate must test two or more such fields and consist only of presence tests (truthiness, `=== undefined`/`null`, `typeof … === \"undefined\"`, `Boolean(…)`, read-only local or inline arrays checked with `.some`/`.every`), `!`, `&&`, `||`, conditionals, equality between Boolean presence tests, Boolean literals, same-body `const` presence aliases and `if (…) return …;` chains. A `superRefine` is reported per top-level `if` before any early `return` or `throw` whose condition is such a test and whose branch only calls `ctx.addIssue`.",
    "A refinement that rejects only the combination with no field present (a non-empty patch, \"pick at least one\") is silent, as is one that rejects every combination. At most eight fields are compared.",
    "Refinements that also compare values (`low <= high`), read required fields or call helpers are silent. Truthiness treats an empty string or zero as absent, as the refinement already does.",
    "Form-state schemas that a form library edits field by field may keep the refinement; record the finding in the baseline.",
  ],
  examples: [
    {
      id: "presence-refinement",
      scenarioId: "exclusive-optionals",
      title: "A refinement keeps an excluded combination in the inferred type",
      outcome: "match",
      files: [{ path: "src/style.ts", source: "import { z } from 'zod';\nexport const StyleSchema = z\n  .strictObject({ mood: z.enum(['calm', 'bright']).optional(), voice: z.enum(['soft', 'loud']).optional() })\n  .refine((style) => !(style.mood && style.voice), { message: 'Pick a mood or a voice' });\n" }],
      focusPath: "src/style.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "union-of-shapes",
      scenarioId: "exclusive-optionals",
      title: "A union of the allowed shapes states the exclusion in the type",
      outcome: "no-match",
      files: [{ path: "src/style.ts", source: "import { z } from 'zod';\nexport const StyleSchema = z.union(\n  [\n    z.strictObject({ mood: z.enum(['calm', 'bright']).optional(), voice: z.undefined().optional() }),\n    z.strictObject({ mood: z.undefined().optional(), voice: z.enum(['soft', 'loud']) }),\n  ],\n  { error: 'Pick a mood or a voice' },\n);\n" }],
      focusPath: "src/style.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
