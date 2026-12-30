/** @fileoverview no-restated-extended-schema-type — the documentation and executable examples of `@sarj/no-restated-extended-schema-type`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_RESTATED_EXTENDED_SCHEMA_TYPE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Derive an extended Zod schema's type from its base instead of writing the base fields again.",
  rationale: "With `isolatedDeclarations` an exported schema needs a type annotation, and an extended schema often repeats every field of its base there. TypeScript accepts an annotation with fewer fields than the schema has, so a field added to the base alone still compiles: the extended schema parses it, but its type lacks it.",
  remediation: "In Zod 4, annotate the schema with `z.ZodObject<z.core.util.Extend<typeof BaseSchema.shape, { added: z.ZodString }>>` and list only the fields that `.extend()` adds or replaces. If the extended schema should not have a base field, remove it with `.omit()` as well.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Reports only a module-level `const` whose whole value is `Base.extend({ … })` or `Base.safeExtend({ … })`, when both schemas are annotated with a literal `z.ZodObject<{ … }>` in the same module and at least two inherited fields have the same type in both. A base from another module, or one without a literal annotation, is not checked.",
    "A field that the extension replaces is not compared. If another inherited field has a different type in the two annotations, the rule stays silent, even when the types mean the same.",
    "Not checked: a second type argument such as `z.core.$strict`, optional or computed members, a spread or a shape variable in `.extend()`, a method after it such as `.strict()`, and `.pick()`, `.omit()` or `.partial()`.",
    "Skipped: an annotation with a comment inside, a file that mentions `zod/v3`, which has no `z.core.util.Extend`, and generated files.",
  ],
  examples: [
    {
      id: "derived-type",
      title: "Derive the type from the base schema",
      outcome: "no-match",
      files: [{ path: "src/member.ts", source: `import { z } from "zod";
export const UserSchema: z.ZodObject<{ id: z.ZodString; name: z.ZodString }> = z.object({ id: z.string(), name: z.string() });
export const MemberSchema: z.ZodObject<
  z.core.util.Extend<typeof UserSchema.shape, { teamId: z.ZodString }>
> = UserSchema.extend({ teamId: z.string() });` }],
      focusPath: "src/member.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "restated-fields",
      title: "Do not write the base fields again",
      outcome: "match",
      files: [{ path: "src/member.ts", source: `import { z } from "zod";
export const UserSchema: z.ZodObject<{ id: z.ZodString; name: z.ZodString }> = z.object({ id: z.string(), name: z.string() });
export const MemberSchema: z.ZodObject<{ id: z.ZodString; name: z.ZodString; teamId: z.ZodString }> = UserSchema.extend({ teamId: z.string() });` }],
      focusPath: "src/member.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "missing-field",
      title: "A field added to the base is parsed but missing from the type",
      outcome: "match",
      files: [{ path: "src/member.ts", source: `import { z } from "zod";
const UserSchema: z.ZodObject<{ id: z.ZodString; name: z.ZodString; email: z.ZodString }> = z.object({ id: z.string(), name: z.string(), email: z.string() });
export const MemberSchema: z.ZodObject<{ id: z.ZodString; name: z.ZodString; teamId: z.ZodString }> = UserSchema.extend({ teamId: z.string() });
export type Member = z.infer<typeof MemberSchema>; // has no email` }],
      focusPath: "src/member.ts",
      expectedCount: 1,
    },
  ],
} as const satisfies RuleDocumentation;
