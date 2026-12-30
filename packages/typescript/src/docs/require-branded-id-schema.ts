/** @fileoverview Documentation and executable examples for require-branded-id-schema. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_BRANDED_ID_SCHEMA_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Brand Zod identifier schemas so validated identifiers retain their domain.",
  rationale:
    "Validating the format of a scenario ID or session ID still produces a plain string. Distinct brands let TypeScript catch swaps between roles that use the same primitive representation.",
  remediation:
    "Apply a distinct Zod brand to each identifier domain at its parse boundary. Derive the TypeScript ID type with z.output or z.infer, and reuse its schema in objects that carry the ID.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Scalar chains and object factories must resolve to direct value imports from zod or zod/v4. Generated files and opaque chains are skipped.",
    "Object checks inspect direct ID fields and follow one earlier inferred local alias for an optional, nullable, or nullish schema. An opaque schema reference named *IdSchema counts as a brand signal by convention.",
    "A bare id needs type information. The public output must expose it alongside two distinct branded ID roles with the same primitive representation. This check covers module-level object constants exposed by a direct export, a public z.infer or z.output type, an exported z.array or an exported transform that spreads the record without replacing identifiers. It skips extensions and opaque transformations.",
    "Role names can describe the same domain, such as sourceId and targetId. Wire contracts may need to keep primitive types until they are parsed into application types.",
  ],
  examples: [
    {
      id: "recording-ids-without-brands",
      title: "A take and a session validate as the same type",
      outcome: "match",
      files: [{ path: "src/recording.ts", source: "import { z } from 'zod';\nexport const RecordingSchema = z.strictObject({ takeId: z.uuid(), sessionId: z.uuid() });" }],
      focusPath: "src/recording.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "recording-ids-with-brands",
      title: "Brand each parsed identifier with its own domain",
      outcome: "no-match",
      files: [{ path: "src/recording.ts", source: "import { z } from 'zod';\nconst TakeIdSchema = z.uuid().brand<'TakeId'>();\nconst SessionIdSchema = z.uuid().brand<'SessionId'>();\nexport const RecordingSchema = z.strictObject({ takeId: TakeIdSchema, sessionId: SessionIdSchema });" }],
      focusPath: "src/recording.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
