/** @fileoverview no-open-record-in-domain-model — the documentation and executable examples of `@sarj/no-open-record-in-domain-model`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_OPEN_RECORD_IN_DOMAIN_MODEL_DOCUMENTATION = {
  defaultLevel: "warning",
  requiresTypeInformation: false,
  summary:
    "Disallow open Record<string, unknown> or Record<string, any> index bags in exported domain models and API contracts.",
  rationale:
    "Exposing `Record<string, unknown>` or `{ [key: string]: unknown }` in exported interfaces, props, or API signatures erases domain invariants and pushes ad-hoc runtime checks onto every caller.",
  remediation:
    "Declare a typed interface or Zod schema for known fields, or reference an explicit named helper alias such as `JsonObject` for intentionally arbitrary metadata bags.",
  category: "correctness",
  limitations: [
    "Checks exported interfaces, exported type aliases, and exported function parameter and return annotations. Named metadata helper aliases (`JsonObject`, `JsonRecord`, `JsonMap`, `MetadataBag`, `*Metadata`) are exempt so genuine arbitrary JSON bags remain expressible.",
    "Declaration files (`.d.ts`), test files, and generated files are excluded.",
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
