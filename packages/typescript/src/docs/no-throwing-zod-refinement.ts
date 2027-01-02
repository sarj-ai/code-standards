/** @fileoverview no-throwing-zod-refinement — the documentation and executable examples of `@sarj/no-throwing-zod-refinement`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_THROWING_ZOD_REFINEMENT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Keep Zod refinements from throwing on a value that an earlier check refused.",
  rationale:
    "Zod runs `refine` and `superRefine` even when an earlier check such as `z.url()` has failed. A callback that then calls `new URL(value)` throws, and Zod does not catch it: `safeParse` throws a `TypeError` without a field name, and a request handler answers a broken request with a server error.",
  remediation:
    "For a URL, test the value first with `URL.canParse(value)`, or stop at the failed check with `z.url({ abort: true })`. `abort` needs Zod 4; Zod 3 ignores it. For other text, catch the error inside the callback and refuse the value.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Knows `new URL` without a base, `new RegExp`, `JSON.parse`, `BigInt`, `atob`, `decodeURI`, `decodeURIComponent` and `new Date(value).toISOString()`, also through up to two helper functions of the same file.",
    "Follows string schemas, and string fields read directly from an object schema, that are declared in the same file. Imported schemas, unions, arrays, nested fields, wrappers such as `z.optional(...)`, text joined with `+` and `check` are not reported.",
    "A callback is accepted when the call stands in a `try`, after any earlier `try`, or after a test that calls a function, even if that does not prove the value. A schema where any check uses `abort` is accepted too.",
    "Zod skips a `transform` and the second schema of a `pipe` after a failed check, so neither is reported.",
  ],
  examples: [
    {
      id: "aborting-url",
      scenarioId: "origin",
      title: "The failed URL check stops the chain",
      outcome: "no-match",
      files: [{
        path: "src/webhook-settings.ts",
        source: `import { z } from "zod";

export const OriginSchema = z
  .url({ abort: true })
  .refine((value) => new URL(value).origin === value, "Expected an origin");`,
      }],
      focusPath: "src/webhook-settings.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "throwing-url",
      scenarioId: "origin",
      title: "The refinement parses text that is not a URL",
      outcome: "match",
      files: [{
        path: "src/webhook-settings.ts",
        source: `import { z } from "zod";

export const OriginSchema = z
  .url()
  .refine((value) => new URL(value).origin === value, "Expected an origin");`,
      }],
      focusPath: "src/webhook-settings.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
