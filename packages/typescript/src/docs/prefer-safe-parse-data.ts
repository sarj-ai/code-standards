/** @fileoverview prefer-safe-parse-data — the documentation and executable examples of `@sarj/prefer-safe-parse-data`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_SAFE_PARSE_DATA_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Read `data` of a Zod `safeParse` result directly instead of choosing it by `success`.",
  rationale:
    "A failed Zod result has no `data`, so `parsed.success ? parsed.data : undefined` says the same as `parsed.data`. The check and the variable suggest a decision that is not there. With another fallback, `?? fallback` says it in one expression.",
  remediation:
    "Write `schema.safeParse(value).data`, or `schema.safeParse(value).data ?? fallback`. Keep the check when the code also reads `error` or does something else on failure.",
  category: "maintainability",
  autofix: "safe",
  requiresTypeInformation: false,
  limitations: [
    "Conditional expressions and pairs of returns are read when the result is a `const` that is used only for this one choice. Destructured results are not followed.",
    "The schema is a Zod expression, a constant built from one, a name whose type annotation comes from Zod, or an imported name that ends in `Schema` or starts with `Z` and a capital. Other names, properties such as `options.schema`, and results of schema factories are not reported.",
    "`undefined` as the fallback is always reported. `null` is reported only when the schema in this file cannot return `undefined`, and any other fallback only when it cannot return `null` either. Parameters, defaults, transforms that do not return an object, array or template literal, `z.unknown()`, `z.any()` and `z.custom()` are unknown and not reported then. An imported schema is reported without a fix, because its definition is in another file.",
    "The fix also removes the variable when the choice directly follows it. It keeps an annotated variable, and it is not offered when a comment would be lost, the parse is awaited, or the fallback contains an object or array with members, because `??` can give those a narrower type.",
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
  ],
} as const satisfies RuleDocumentation;
