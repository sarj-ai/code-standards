/** @fileoverview prefer-strict-request-schema — the documentation and executable examples of `@sarj/prefer-strict-request-schema`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_STRICT_REQUEST_SCHEMA_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Declare a module's own request schemas strict once one of them is strict.",
  rationale: "`z.object` drops unknown keys, so a misspelt flag such as `?dry_run=true` is ignored and the request runs with the default, while the module's strict request schemas would answer 400.",
  remediation: "Declare the request schema with `z.strictObject({...})`, like the module's strict request schema.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Request schemas are module-level consts named in a route `request` object (`query`, `params`, `headers`, `cookies`, or a `schema` under `body`) or passed to `zValidator`. Reports only `z.object` chains with at least one key made optional or defaulted in its own chain, and only in modules where another such schema is strict; all-required objects, loose objects, response schemas and modules with no strict request schema are not reported.",
  ],
  examples: [
    { id: "strict-requests", title: "Reject unknown request keys", outcome: "no-match", files: [{ path: "src/router.ts", source: "import { z } from 'zod';\nconst ArchiveSchema = z.strictObject({ mode: z.enum(['audit', 'apply']) });\nconst BackfillQuerySchema = z.strictObject({ dryRun: z.enum(['true', 'false']).optional() });\nexport const routes = [\n  { path: '/archive', request: { body: { content: { 'application/json': { schema: ArchiveSchema } } } } },\n  { path: '/backfill', request: { query: BackfillQuerySchema } },\n];\n" }], focusPath: "src/router.ts", expectedCount: 0, public: true },
    { id: "strip-request", title: "Do not strip a request key in a strict module", outcome: "match", files: [{ path: "src/router.ts", source: "import { z } from 'zod';\nconst ArchiveSchema = z.strictObject({ mode: z.enum(['audit', 'apply']) });\nconst BackfillQuerySchema = z.object({ dryRun: z.enum(['true', 'false']).optional() });\nexport const routes = [\n  { path: '/archive', request: { body: { content: { 'application/json': { schema: ArchiveSchema } } } } },\n  { path: '/backfill', request: { query: BackfillQuerySchema } },\n];\n" }], focusPath: "src/router.ts", expectedCount: 1, public: true },
  ],
} as const satisfies RuleDocumentation;
