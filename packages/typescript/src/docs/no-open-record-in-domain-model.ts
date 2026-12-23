/** @fileoverview no-open-record-in-domain-model — the documentation and executable examples of `@sarj/no-open-record-in-domain-model`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_OPEN_RECORD_IN_DOMAIN_MODEL_DOCUMENTATION = {
  defaultLevel: "error",
  requiresTypeInformation: false,
  summary:
    "Disallow open Record<string, unknown> or Record<string, any> index bags in exported domain models and API contracts.",
  rationale:
    "Exposing `Record<string, unknown>` or `{ [key: string]: unknown }` in exported interfaces, props, or API signatures erases domain invariants and pushes ad-hoc runtime checks onto every caller.",
  remediation:
    "Declare a typed interface or Zod schema for known fields, or reference an explicit named helper alias such as `JsonObject` for intentionally arbitrary metadata bags.",
  category: "correctness",
  limitations: [
    "Checks exported interfaces (including `extends` clauses and open index signatures), exported type aliases, exported functions, exported overload signatures, exported arrow or function expressions, and public methods and properties of exported classes. `export { Order }` and `export default submit` count as exports.",
    "An unexported alias such as `type Json = Record<string, unknown>` is reported once, at the alias, when an exported contract uses it. Imported aliases, aliases of aliases, nullable or array aliases, and unexported interfaces are not followed. Class members marked `override`, and classes that implement an interface, are skipped because the contract is declared elsewhere.",
    "Named metadata/schema helper aliases (`JsonObject`, `JsonRecord`, `JsonMap`, `JsonSchema`, `JSONSchema`, `MetadataBag`, `*Metadata`, `*MetadataBag`), single-parameter `unknown`-narrowing type guards (`(value: unknown): value is Record<string, unknown>`), and single-parameter `unknown`-narrowing helpers (`(value: unknown): Record<string, unknown> | null | undefined`) are exempt.",
    "Declaration files (`.d.ts`), test files, script files (`scripts/`, `*.mjs`), and generated files are excluded.",
  ],
  examples: [
    {
      id: "rejects-open-record-in-exported-interface",
      title: "Do not expose Record<string, unknown> in exported domain interfaces",
      outcome: "match",
      files: [
        {
          path: "src/order.ts",
          source: "export interface OrderPayload {\n  readonly id: string;\n  readonly attributes: Record<string, unknown>;\n}\n",
        },
      ],
      focusPath: "src/order.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-explicit-domain-contract-or-named-json-helper",
      title: "Use explicit domain fields or a named JsonObject helper",
      outcome: "no-match",
      files: [
        {
          path: "src/order.ts",
          source: "export type JsonObject = Readonly<Record<string, unknown>>;\nexport interface OrderPayload {\n  readonly id: string;\n  readonly metadata: JsonObject;\n}\n",
        },
      ],
      focusPath: "src/order.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
