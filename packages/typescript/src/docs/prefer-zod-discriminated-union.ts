/** @fileoverview prefer-zod-discriminated-union — Document the Zod discriminator check. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_ZOD_DISCRIMINATED_UNION_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Declare shared literal discriminators on Zod object unions.",
  rationale: "A required discriminator makes variant selection explicit and lets Zod choose the matching object validator directly.",
  remediation: "Use z.discriminatedUnion with the shared literal property and keep every variant's field validators.",
  category: "maintainability",
  autofix: "suggestion",
  limitations: [
    "Requires an import-resolved Zod union containing object schemas that all carry the same required property with pairwise distinct `z.literal` or `z.enum([...])` values. Resolves local const schemas, consts exported from relatively imported modules, refinements and `.transform(...)` pipes, without relying on annotations alone or tracking mutations.",
    "The factory check assumes Zod 4 for bare `zod` imports and also recognizes `zod/v4`. It follows local functions with an expression body or a single return. Their input object must have a required tag independent of the arguments.",
    "Factory calls receive no edit suggestion. Keep the concrete schema type visible, for example by typing the output of `.transform<T>()`. Preserve any contract that depends on a plain union's per-branch errors or introspection.",
    "Options, spreads, duplicate, optional or unproven tags and non-object alternatives are outside the check. The edit changes validation issues and the JSON schema (`oneOf` instead of `anyOf`), so it is a suggestion. It is offered only when a single unambiguous discriminator key exists, the call is non-computed without explicit type arguments, and no explicit variable type annotation would be invalidated.",
  ],
  examples: [
    {
      id: "existing-object-discriminator",
      title: "Use the operation's shared literal tag",
      outcome: "match",
      files: [{ path: "src/command.ts", source: "import { z } from 'zod'; const CommandSchema = z.union([z.object({ kind: z.literal('start'), id: z.string() }), z.object({ kind: z.literal('stop'), reason: z.string() })]);" }],
      focusPath: "src/command.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "discriminated-operation",
      title: "Select the operation from its declared tag",
      outcome: "no-match",
      files: [{ path: "src/command.ts", source: "import { z } from 'zod'; const CommandSchema = z.discriminatedUnion('kind', [z.object({ kind: z.literal('start'), id: z.string() }), z.object({ kind: z.literal('stop'), reason: z.string() })]);" }],
      focusPath: "src/command.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
