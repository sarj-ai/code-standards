/** @fileoverview no-erased-zod-literal-union — the documentation and executable examples of `@sarj/no-erased-zod-literal-union`. */

import type { RuleDocumentation } from "../documentation.js";

const CLIENT =
  'import { z } from "zod"; type Locale = "en" | "fr"; const LocaleSchema = z.enum(["en", "fr"]); declare const client: { getRule(): Promise<{ id: string; locale: Locale }> };';

export const NO_ERASED_ZOD_LITERAL_UNION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Keep a closed string domain when a Zod schema decodes an already-typed value.",
  rationale:
    "A hand-written decoder that declares `z.string()` for a field the producer already types as a string-literal union turns a closed domain into an open string. Readers then re-parse, cast or compare against literals that the type no longer checks.",
  remediation:
    "Decode the field with the enum or literal schema of the same domain (often the generated client's), and give the decoded contract the matching named union.",
  category: "correctness",
  requiresTypeInformation: true,
  autofix: "none",
  limitations: [
    "Requires type information and strict null checks. Checks direct parse, safeParse, parseAsync and safeParseAsync calls on Zod 4 schemas, comparing the argument type with the schema output through object properties and array elements up to four levels deep.",
    "Reports a plain `string` output only where every present member of the argument's property is a string literal and there are at least two of them. Open strings, single literal tags, intersections and number domains are silent.",
    "Unknown boundary input has no declared domain and is never reported. Tests, stories and generated code are excluded. One report is made per schema expression and field path in a file.",
  ],
  examples: [
    {
      id: "erased-domain",
      title: "A decoder widens a generated domain to string",
      outcome: "match",
      files: [{ path: "src/rule.ts", source: CLIENT + "const RuleSchema = z.object({ id: z.string(), locale: z.string() }); export async function load() { return RuleSchema.parse(await client.getRule()); }" }],
      focusPath: "src/rule.ts",
      expectedCount: 1,
      public: true,
      installedDependencies: [{ module: "zod", version: "4.6.7" }],
    },
    {
      id: "kept-domain",
      title: "Decode the field with the domain's schema",
      outcome: "no-match",
      files: [{ path: "src/rule.ts", source: CLIENT + "const RuleSchema = z.object({ id: z.string(), locale: LocaleSchema }); export async function load() { return RuleSchema.parse(await client.getRule()); }" }],
      focusPath: "src/rule.ts",
      expectedCount: 0,
      public: true,
      installedDependencies: [{ module: "zod", version: "4.6.7" }],
    },
  ],
} as const satisfies RuleDocumentation;
