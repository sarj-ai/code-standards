/** @fileoverview no-unvalidated-json-response-cast — the documentation and executable examples of `@sarj/no-unvalidated-json-response-cast`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNVALIDATED_JSON_RESPONSE_CAST_DOCUMENTATION = {
  defaultLevel: "warning",
  requiresTypeInformation: false,
  summary: "Require Zod runtime validation before typing HTTP JSON responses or JSON.parse output.",
  rationale:
    "Type assertions on `response.json()` or `JSON.parse()` erase runtime boundary checks, allowing malformed or drifted API payloads to enter application code as trusted types.",
  remediation:
    "Pass the parsed JSON value through a Zod schema (`schema.parse(await response.json())` or `schema.safeParse(JSON.parse(raw))`), and expose a separate void helper instead of returning `null as T`.",
  category: "correctness",
  limitations: [
    "Tracks direct `.json()` / `JSON.parse()` expressions and single-binding local `const` aliases within the same module. Casts to `unknown` are allowed so callers can validate downstream.",
    "Test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "rejects-unvalidated-response-json-cast",
      title: "Do not cast response.json() directly to a domain type",
      outcome: "match",
      files: [
        {
          path: "src/client.ts",
          source: "export interface User { readonly id: string }\nexport async function fetchUser(response: Response): Promise<User> {\n  return (await response.json()) as User;\n}\n",
        },
      ],
      focusPath: "src/client.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-zod-validated-response",
      title: "Validate response.json() with a Zod schema",
      outcome: "no-match",
      files: [
        {
          path: "src/client.ts",
          source: "export interface Schema<T> { readonly parse: (value: unknown) => T }\nexport async function fetchUser<T>(response: Response, schema: Schema<T>): Promise<T> {\n  const raw: unknown = await response.json();\n  return schema.parse(raw);\n}\n",
        },
      ],
      focusPath: "src/client.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
