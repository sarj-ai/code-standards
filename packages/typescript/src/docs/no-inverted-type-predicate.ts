/** @fileoverview no-inverted-type-predicate — the documentation and executable examples of `@sarj/no-inverted-type-predicate`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_INVERTED_TYPE_PREDICATE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not return true from a type predicate on the path where its own schema parse failed.",
  rationale: "TypeScript trusts a `value is T` body without checking it, so `if (!parsed.success) return true` narrows every value the schema rejected into `T`.",
  remediation: "Return false when the check fails, or return the check itself, such as `Schema.safeParse(value).success`.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Reports `return true` as the whole consequent of an `if` testing `!x.success` on a `safeParse` result inside a function annotated `value is T`. Failed `typeof` or `instanceof` tests are not reported, because a predicate may claim the complement type; assertion signatures and other paths are not inspected.",
  ],
  examples: [
    { id: "checked-predicate", title: "Return the parse result", outcome: "no-match", files: [{ path: "src/guards.ts", source: "import { z } from 'zod';\nconst DefinitionSchema = z.object({ content: z.string() });\ntype Definition = z.infer<typeof DefinitionSchema>;\nexport function isDefinition(value: unknown): value is Definition {\n  return DefinitionSchema.safeParse(value).success;\n}\n" }], focusPath: "src/guards.ts", expectedCount: 0, public: true },
    { id: "inverted-predicate", title: "Do not accept a value the schema rejected", outcome: "match", files: [{ path: "src/guards.ts", source: "import { z } from 'zod';\nconst DefinitionSchema = z.object({ content: z.string() });\ntype Definition = z.infer<typeof DefinitionSchema>;\nexport function isDefinition(value: unknown): value is Definition {\n  const definition = DefinitionSchema.safeParse(value);\n  if (!definition.success) return true;\n  return definition.data.content.length > 0;\n}\n" }], focusPath: "src/guards.ts", expectedCount: 1, public: true },
  ],
} as const satisfies RuleDocumentation;
