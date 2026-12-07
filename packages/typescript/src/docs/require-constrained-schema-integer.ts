/** @fileoverview require-constrained-schema-integer — the documentation and executable examples of `@sarj/require-constrained-schema-integer`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_CONSTRAINED_SCHEMA_INTEGER_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Declare a numeric domain on Zod object fields.",
  rationale: "A bare number schema accepts fractions or signed values for counts and pagination. Numeric coercion also accepts values outside many input domains. Schema constraints give downstream arithmetic a validated contract.",
  remediation: "Declare the applicable numeric constraint or reuse a named domain schema. Give limit an integer lower bound of at least one and version an integer lower bound of at least zero.",
  category: "correctness",
  limitations: [
    "Checks direct properties of runtime-imported Zod object, strictObject and looseObject schemas. Requires an explicit numeric check for coerced numbers and bare number schemas on count, attempt, retry and pagination fields. Signed count changes and unrelated numeric names are excluded from the plain-number check.",
    "Named schema aliases, imported domain schemas, unions, callbacks and transformations are excluded. Dynamic lower bounds count as an explicit reviewed constraint; generated/vendor files are excluded, and maintained tests are checked.",
    "Version zero remains valid; limits require at least one. Numeric custom sentinels require a precise named domain schema or an explained local suppression. No automatic runtime contract change is offered.",
  ],
  examples: [
    { id: "unconstrained-limit", title: "A number is broader than a limit", outcome: "match", files: [{ path: "src/options.ts", source: "import { z } from 'zod'; const OptionsSchema = z.object({ limit: z.number() });" }], focusPath: "src/options.ts", expectedCount: 1, public: true },
    { id: "constrained-fields", title: "Declare the numeric domain", outcome: "no-match", files: [{ path: "src/options.ts", source: "import { z } from 'zod'; const OptionsSchema = z.object({ limit: z.number().int().positive(), version: z.int().nonnegative() });" }], focusPath: "src/options.ts", expectedCount: 0, public: true },
    { id: "count-and-coercion-before", scenarioId: "count-and-coercion", title: "A count and a coerced value lack numeric constraints", outcome: "match", files: [{ path: "src/options.ts", source: "import { z } from 'zod'; const OptionsSchema = z.object({ rowCount: z.number(), threshold: z.coerce.number().optional() });" }], focusPath: "src/options.ts", expectedCount: 2, public: true },
    { id: "count-and-coercion-after", scenarioId: "count-and-coercion", title: "Choose a domain for each numeric input", outcome: "no-match", files: [{ path: "src/options.ts", source: "import { z } from 'zod'; const OptionsSchema = z.object({ rowCount: z.int().nonnegative(), threshold: z.coerce.number().min(0).max(1).optional() });" }], focusPath: "src/options.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
