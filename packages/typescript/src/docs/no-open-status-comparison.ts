/** @fileoverview Documents no-open-status-comparison and its executable examples. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_OPEN_STATUS_COMPARISON_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use a named literal union for owned status members compared against string literals.",
  rationale:
    "A string-typed state allows misspelled or unsupported values to enter code that handles a finite set of states.",
  remediation:
    "Define a named literal union at the declaration. Validate incoming values against the same set at the boundary.",
  category: "correctness",
  requiresTypeInformation: true,
  limitations: [
    "Checks strict equality and inequality, switch cases, and literal-array includes calls in TypeScript source. Reports the first comparison per member declaration in each file.",
    "Skips tests, generated and dependency declarations, and recognized provider wire fields.",
    "An explicitly string-typed parameter or local binding also qualifies when a switch, sequential terminal equality guards or a literal membership guard handles two or more distinct values and rejects the remainder by throwing. The binding must stay unchanged in the same function. This profile is syntax-only.",
  ],
  examples: [
    {
      id: "closed-string-dispatch",
      scenarioId: "closed-dispatch",
      title: "Declare the closed domain of a dispatcher",
      outcome: "match",
      files: [{ path: "reason.ts", source: 'function label(reason: string) { switch (reason) { case "busy": return "Busy"; case "failed": return "Failed"; default: throw new Error(reason); } }' }],
      focusPath: "reason.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "named-string-dispatch",
      scenarioId: "closed-dispatch",
      title: "Give the dispatcher a named input domain",
      outcome: "no-match",
      files: [{ path: "reason.ts", source: 'type Reason = "busy" | "failed"; function label(reason: Reason) { switch (reason) { case "busy": return "Busy"; case "failed": return "Failed"; } }' }],
      focusPath: "reason.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "open-preview-state",
      title: "Reject open state on a saved preview",
      outcome: "match",
      files: [
        {
          path: "preview.ts",
          source:
            'declare const changed: { state: string } | undefined;\nif (changed?.state === "succeeded") publish();\ndeclare function publish(): void;\n',
        },
      ],
      focusPath: "preview.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "closed-flags-status",
      title: "Use a closed status for scenario flags",
      outcome: "no-match",
      files: [
        {
          path: "flags.ts",
          source:
            'type FlagsState = { status: "loading" } | { status: "loaded"; flags: string[] };\ndeclare const state: FlagsState;\nexport const flags = state.status === "loaded" ? state.flags : [];\n',
        },
      ],
      focusPath: "flags.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "outside-owned-declarations",
      title: "Keep dependency and generated statuses open",
      outcome: "no-match",
      files: [
        {
          path: "node_modules/status-provider/index.ts",
          source: "export interface ProviderResult { status: string }\n",
        },
        {
          path: "generated-contract.ts",
          source: "// @generated\nexport interface GeneratedResult { status: string }\n",
        },
        {
          path: "consumer.ts",
          source:
            'import type { ProviderResult } from "status-provider";\nimport type { GeneratedResult } from "./generated-contract.js";\ndeclare const external: ProviderResult;\ndeclare const generated: GeneratedResult;\nexternal.status === "ready";\ngenerated.status === "ready";\n',
        },
      ],
      focusPath: "consumer.ts",
      expectedCount: 0,
    },
  ],
} as const satisfies RuleDocumentation;
