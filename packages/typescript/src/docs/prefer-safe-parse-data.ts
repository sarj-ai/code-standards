/** @fileoverview prefer-safe-parse-data — the documentation and executable examples of `@sarj/prefer-safe-parse-data`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_SAFE_PARSE_DATA_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Read `data` of a Zod `safeParse` result directly instead of choosing it by `success`.",
  rationale:
    "A failed Zod result has no `data`, so `parsed.success ? parsed.data : undefined` says the same as `parsed.data`. The check and the variable suggest a decision that is not there. With another fallback, `?? fallback` says it in one expression.",
  remediation:
    "Write `schema.safeParse(value).data` or `schema.safeParse(value).data ?? fallback`. For a field, write `parsed.data?.field`. Add `?? fallback` only when a parsed field cannot be null or undefined. Keep the check when the code also reads `error` or does something else on failure.",
  category: "maintainability",
  autofix: "safe",
  requiresTypeInformation: false,
  limitations: [
    "Conditional expressions and pairs of returns are read when the result is a `const` that is used only for this one choice. Destructured results are not followed.",
    "The schema is a Zod expression, a constant built from one, a name whose type annotation comes from Zod, or an imported name that ends in `Schema` or starts with `Z` and a capital. Other names, properties such as `options.schema`, and results of schema factories are not reported.",
    "`undefined` as the fallback is always reported. `null` is reported only when the schema in this file cannot return `undefined`, and any other fallback only when it cannot return `null` either. Parameters, defaults, transforms that do not return an object, array or template literal, `z.unknown()`, `z.any()` and `z.custom()` are unknown and not reported then. An imported schema is reported without a fix, because its definition is in another file.",
    "Field reads are reported for an unannotated result, with dots or literal keys. With `undefined` as the fallback, any field is reported when the schema is known or assumed to return neither null nor undefined. A bare `return;` and `void 0` are not reported. TypeScript merges overlapping members of a union in a conditional but not in `parsed.data?.field`, so the inferred type of such a field can become a wider union; the value is the same.",
    "With another fallback, which must be a primitive literal, the field must be a proven required scalar of a plain local object schema used only for parsing, directly or through nested inline object schemas. Enum fields use inline string lists.",
    "A choice between money and `0`, such as `parsed.success ? parsed.data.balance : 0`, is not reported. `?? 0` would still present a failed parse as a measured amount, which `no-missing-money-as-zero` forbids. Handle the failure instead.",
    "Field proofs require a shape literal containing ordinary, noncomputed data properties. They cover constructors, refinements and parse calls in simple forms without option arguments that could change the schema's shape or output. Of the object methods, only `.loose()`, `.passthrough()`, `.strict()` and `.strip()` without arguments are accepted.",
    "For whole-result reads the fix also removes the variable when the choice directly follows it. It keeps an annotated variable, and it is not offered when a comment would be lost, the parse is awaited, or the fallback contains an object or array with members, because `??` can give those a narrower type. Nor is it offered when `(parsed.success ? … : undefined)` is called, asserted or read further: drop the parentheses there too, as in `parsed.data?.name.trim()`.",
  ],
  examples: [
    {
      id: "checks-success",
      title: "Do not check `success` to get `undefined`",
      outcome: "match",
      files: [{
        path: "src/read-order.ts",
        source: 'import { z } from "zod";\n\nconst OrderSchema = z.object({ id: z.string() });\n\nexport function readOrder(value: unknown) {\n  const parsed = OrderSchema.safeParse(value);\n  return parsed.success ? parsed.data : undefined;\n}\n',
      }],
      fixedFiles: [{
        path: "src/read-order.ts",
        source: 'import { z } from "zod";\n\nconst OrderSchema = z.object({ id: z.string() });\n\nexport function readOrder(value: unknown) {\n  return OrderSchema.safeParse(value).data;\n}\n',
      }],
      focusPath: "src/read-order.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "reads-data",
      title: "Read `data`",
      outcome: "no-match",
      files: [{
        path: "src/read-order.ts",
        source: 'import { z } from "zod";\n\nconst OrderSchema = z.object({ id: z.string() });\n\nexport function readOrder(value: unknown) {\n  return OrderSchema.safeParse(value).data;\n}\n',
      }],
      focusPath: "src/read-order.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "returns-fallback",
      scenarioId: "fallback",
      title: "Do not return a fallback from a separate branch",
      outcome: "match",
      files: [{
        path: "src/read-tags.ts",
        source: 'import { z } from "zod";\n\nconst TagsSchema = z.array(z.string());\n\nexport function readTags(value: unknown) {\n  const parsed = TagsSchema.safeParse(value);\n  if (!parsed.success) return [];\n  return parsed.data;\n}\n',
      }],
      fixedFiles: [{
        path: "src/read-tags.ts",
        source: 'import { z } from "zod";\n\nconst TagsSchema = z.array(z.string());\n\nexport function readTags(value: unknown) {\n  return TagsSchema.safeParse(value).data ?? [];\n}\n',
      }],
      focusPath: "src/read-tags.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "nullable-data",
      scenarioId: "fallback",
      title: "A valid `null` is not a failure",
      outcome: "no-match",
      files: [{
        path: "src/read-note.ts",
        source: 'import { z } from "zod";\n\nconst NoteSchema = z.string().nullable();\n\nexport function readNote(value: unknown) {\n  const parsed = NoteSchema.safeParse(value);\n  return parsed.success ? parsed.data : "unreadable";\n}\n',
      }],
      focusPath: "src/read-note.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "returns-required-field",
      scenarioId: "field",
      title: "Read a required field through optional chaining",
      outcome: "match",
      files: [{
        path: "src/read-count.ts",
        source: 'import { z } from "zod";\n\nconst CountSchema = z.object({ count: z.number() });\n\nexport function readCount(value: unknown) {\n  const parsed = CountSchema.safeParse(value);\n  return parsed.success ? parsed.data.count : 0;\n}\n',
      }],
      fixedFiles: [{
        path: "src/read-count.ts",
        source: 'import { z } from "zod";\n\nconst CountSchema = z.object({ count: z.number() });\n\nexport function readCount(value: unknown) {\n  const parsed = CountSchema.safeParse(value);\n  return parsed.data?.count ?? 0;\n}\n',
      }],
      focusPath: "src/read-count.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "keeps-nullable-field",
      scenarioId: "field",
      title: "Keep the check when a parsed field can be null",
      outcome: "no-match",
      files: [{
        path: "src/read-limit.ts",
        source: 'import { z } from "zod";\n\nconst LimitSchema = z.object({ limit: z.number().nullable() });\n\nexport function readLimit(value: unknown) {\n  const parsed = LimitSchema.safeParse(value);\n  return parsed.success ? parsed.data.limit : 0;\n}\n',
      }],
      focusPath: "src/read-limit.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "reads-nested-field-in-argument",
      scenarioId: "nested-field",
      title: "Read a nested field where the value is used",
      outcome: "match",
      files: [{
        path: "src/show-changes.ts",
        source: 'import { z } from "zod";\n\nconst ResultSchema = z.object({ meta: z.object({ changes: z.number() }) }).loose();\n\nexport function showChanges(value: unknown) {\n  const parsed = ResultSchema.safeParse(value);\n  return String(parsed.success ? parsed.data.meta.changes : 0);\n}\n',
      }],
      fixedFiles: [{
        path: "src/show-changes.ts",
        source: 'import { z } from "zod";\n\nconst ResultSchema = z.object({ meta: z.object({ changes: z.number() }) }).loose();\n\nexport function showChanges(value: unknown) {\n  const parsed = ResultSchema.safeParse(value);\n  return String(parsed.data?.meta.changes ?? 0);\n}\n',
      }],
      focusPath: "src/show-changes.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "money-or-zero",
      scenarioId: "nested-field",
      title: "Money that failed to parse is not zero",
      outcome: "no-match",
      files: [{
        path: "src/read-balance.ts",
        source: 'import { z } from "zod";\n\nconst AccountSchema = z.object({ balance: z.number() });\n\nexport function readBalance(value: unknown) {\n  const parsed = AccountSchema.safeParse(value);\n  return parsed.success ? parsed.data.balance : 0;\n}\n',
      }],
      focusPath: "src/read-balance.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
