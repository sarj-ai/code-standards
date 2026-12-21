/** @fileoverview require-constrained-schema-integer — the documentation and executable examples of `@sarj/require-constrained-schema-integer`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_CONSTRAINED_SCHEMA_INTEGER_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Declare a numeric domain on Zod object fields.",
  rationale: "A bare number schema accepts fractions, negative values, or out-of-range ports and percentages for bounded domain fields. Numeric coercion also accepts values outside many input domains. Schema constraints give downstream arithmetic a validated contract.",
  remediation: "Declare the applicable numeric constraint or reuse a named domain schema: integer >= 1 for limit/page/pageSize, integer >= 0 for version/offset/count/retries/attempts, integer 0..65535 for ports, 0..100 for percentages, and >= 0 for timeout/duration/delay fields.",
  category: "correctness",
  limitations: [
    "Checks direct properties of runtime-imported Zod object, strictObject and looseObject schemas. Enforces integer lower bounds on pagination, count, attempt, retry, offset, and version fields; integer 0..65535 on port fields; 0..100 on non-signed percentage fields; non-negative bounds on millisecond/second duration and timeout fields; and explicit numeric checks on coerced numbers.",
    "Use signedDurationFields in a file-scoped rule override for exact duration field names with an established signed integer wire contract. The configured fields still require integer validation, and other numeric fields keep their regular policy.",
    "Signed role prefixes such as delta, diff, change, adjustment, trend, growth, variance, gain, loss, and margin remain excluded. Named schema aliases, imported domain schemas, unions, callbacks and transformations are excluded. Dynamic bounds count as an explicit reviewed constraint; generated/vendor files are excluded, and maintained tests are checked.",
    "Version zero and ephemeral port zero remain valid; limits, page, and pageSize require at least one. Numeric custom sentinels require a precise named domain schema or an explained local suppression. No automatic runtime contract change is offered.",
  ],
  examples: [
    { id: "unconstrained-limit", title: "A number is broader than a limit", outcome: "match", files: [{ path: "src/options.ts", source: "import { z } from 'zod'; const OptionsSchema = z.object({ limit: z.number() });" }], focusPath: "src/options.ts", expectedCount: 1, public: true },
    { id: "constrained-fields", title: "Declare the numeric domain", outcome: "no-match", files: [{ path: "src/options.ts", source: "import { z } from 'zod'; const OptionsSchema = z.object({ limit: z.number().int().positive(), version: z.int().nonnegative() });" }], focusPath: "src/options.ts", expectedCount: 0, public: true },
    { id: "signed-wire-duration-before", scenarioId: "signed-wire-duration", title: "A signed wire duration still requires integer validation", outcome: "match", files: [{ path: "src/wire-settings.ts", source: "import { z } from 'zod'; const WireSettings = z.object({ providerTimeoutMs: z.number().nullish() });" }], focusPath: "src/wire-settings.ts", expectedCount: 1, public: true, ruleOptions: [{ signedDurationFields: ["providerTimeoutMs"] }] },
    { id: "signed-wire-duration-after", scenarioId: "signed-wire-duration", title: "Preserve a signed integer wire duration", outcome: "no-match", files: [{ path: "src/wire-settings.ts", source: "import { z } from 'zod'; const WireSettings = z.object({ providerTimeoutMs: z.int().nullish() });" }], focusPath: "src/wire-settings.ts", expectedCount: 0, public: true, ruleOptions: [{ signedDurationFields: ["providerTimeoutMs"] }] },
    { id: "count-and-coercion-before", scenarioId: "count-and-coercion", title: "A count and a coerced value lack numeric constraints", outcome: "match", files: [{ path: "src/options.ts", source: "import { z } from 'zod'; const OptionsSchema = z.object({ rowCount: z.number(), threshold: z.coerce.number().optional() });" }], focusPath: "src/options.ts", expectedCount: 2, public: true },
    { id: "count-and-coercion-after", scenarioId: "count-and-coercion", title: "Choose a domain for each numeric input", outcome: "no-match", files: [{ path: "src/options.ts", source: "import { z } from 'zod'; const OptionsSchema = z.object({ rowCount: z.int().nonnegative(), threshold: z.coerce.number().min(0).max(1).optional() });" }], focusPath: "src/options.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
