/** @fileoverview Documents no-open-status-comparison and its executable examples. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_OPEN_STATUS_COMPARISON_DOCUMENTATION = {
  defaultLevel: "error",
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
    "A destructured inline parameter without a default can preserve a wire status through indexed access to directly declared matching status members, including an intersection with string.",
    "An explicitly string-typed parameter or local binding also qualifies when a switch, sequential terminal equality guards or a literal membership guard handles two or more distinct values and rejects the remainder by throwing. The binding must stay unchanged in the same function. This profile is syntax-only.",
    "A string parameter, optionally null or undefined, also qualifies when it is compared with a non-empty literal and its function is only called directly in the same module with variables or members whose types fit one closed union of string literals. Every literal it is compared with must be in that union. The caller types are the evidence: the rule ignores names and doesn't judge whether a helper is meant to accept any text. Exported functions, functions passed as values, type predicates, overloads and reassigned parameters stay silent, as do Map and Set lookups.",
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
      id: "closed-caller-string-parameter",
      scenarioId: "closed-callers",
      title: "Keep the caller's union in a private helper",
      outcome: "match",
      files: [{ path: "voice.ts", source: 'export type Status = "ready" | "processing" | "failed";\nfunction outcome(status: string) {\n  return status === "failed" ? "Failed" : "Started";\n}\nexport const label = (voice: { status: Status }) => outcome(voice.status);\n' }],
      focusPath: "voice.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "closed-caller-named-parameter",
      scenarioId: "closed-callers",
      title: "Give the private helper the caller's type",
      outcome: "no-match",
      files: [{ path: "voice.ts", source: 'export type Status = "ready" | "processing" | "failed";\nfunction outcome(status: Status) {\n  return status === "failed" ? "Failed" : "Started";\n}\nexport const label = (voice: { status: Status }) => outcome(voice.status);\n' }],
      focusPath: "voice.ts",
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
    {
      id: "projected-owned-status",
      scenarioId: "projected-status",
      title: "Give an owned status a closed domain at its source",
      outcome: "match",
      files: [
        {
          path: "job-label.ts",
          source:
            'interface Job { status: string | null }\ninterface Summary { status: Job["status"] }\nexport function variant({ status }: { status: Summary["status"] & string }) {\n  return status === "done" ? "success" : "secondary";\n}\n',
        },
      ],
      focusPath: "job-label.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "projected-wire-status",
      scenarioId: "projected-status",
      title: "Preserve the status type of a generated wire contract",
      outcome: "no-match",
      files: [
        {
          path: "call-label.ts",
          source:
            'import type { WireCall } from "./generated-wire.js";\ninterface CallSummary { status: WireCall["status"] }\nexport function variant({ status }: { status: (CallSummary["status"]) & string }) {\n  return status === "done" ? "success" : "secondary";\n}\n',
        },
        {
          path: "generated-wire.ts",
          source: "// @generated\nexport type WireCall = { status: string | null };\n",
        },
      ],
      focusPath: "call-label.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "parenthesized-parameter-projection",
      title: "Preserve a projected wire status through type parentheses",
      outcome: "no-match",
      files: [
        {
          path: "generated-wire.ts",
          source: "// @generated\nexport type Wire = ({ status: string | null });\n",
        },
        {
          path: "consumer.ts",
          source:
            'import type { Wire } from "./generated-wire.js";\ntype Summary = ({ status: (Wire)[("status")] });\nexport function label({ status }: ({ status: (Summary["status"]) & (string) })) {\n  return status === "done";\n}\n',
        },
      ],
      focusPath: "consumer.ts",
      expectedCount: 0,
    },
    {
      id: "defaulted-projected-status",
      title: "Keep checking projected statuses with local fallback values",
      outcome: "match",
      files: [
        {
          path: "generated-wire.ts",
          source: "// @generated\nexport interface Wire { status: string | null }\n",
        },
        {
          path: "consumer.ts",
          source:
            'import type { Wire } from "./generated-wire.js";\ndeclare function fallback(): string;\nexport function withFieldDefault({ status = fallback() }: { status?: Wire["status"] & string }) {\n  return status === "ready";\n}\nexport function withParameterDefault({ status }: { status: Wire["status"] & string } = { status: fallback() }) {\n  return status === "complete";\n}\n',
        },
      ],
      focusPath: "consumer.ts",
      expectedCount: 2,
    },
    {
      id: "widened-wire-status",
      title: "Keep checking an owned status widened by a mapped type",
      outcome: "match",
      files: [
        {
          path: "generated-wire.ts",
          source: '// @generated\nexport interface Wire { status: "done" | "failed" }\n',
        },
        {
          path: "consumer.ts",
          source:
            'import type { Wire } from "./generated-wire.js";\ntype Widen<T> = { [K in keyof T]: string };\ninterface Owned extends Widen<Wire> {}\ninterface Summary { status: Owned["status"] }\ndeclare const summary: Summary;\nsummary.status === "done";\ninterface Projection { status: Wire["status"] }\ndeclare const widened: Widen<Projection>;\nwidened.status === "done";\ninterface ParameterProjection { status: Wire["status"] }\nexport function matches({ status }: Widen<ParameterProjection>) {\n  return status === "done";\n}\n',
        },
      ],
      focusPath: "consumer.ts",
      expectedCount: 3,
    },
    {
      id: "renamed-wire-label",
      title: "Keep checking a wire label renamed to status",
      outcome: "match",
      files: [
        {
          path: "generated-wire.ts",
          source: "// @generated\nexport interface Wire { displayText: string }\n",
        },
        {
          path: "consumer.ts",
          source:
            'import type { Wire } from "./generated-wire.js";\nexport function matches({ displayText: status }: { displayText: Wire["displayText"] }) {\n  return status === "ready";\n}\n',
        },
      ],
      focusPath: "consumer.ts",
      expectedCount: 1,
    },
    {
      id: "locally-widened-type-utility",
      title: "Keep checking a wire status widened by a local utility",
      outcome: "match",
      files: [
        {
          path: "generated-wire.ts",
          source: '// @generated\nexport interface Wire { status: "done" | "failed" }\n',
        },
        {
          path: "consumer.ts",
          source:
            '/// <reference no-default-lib="true" />\n/// <reference lib="es5" />\nimport type { Wire } from "./generated-wire.js";\ntype NonNullable<T> = T extends string ? string : T;\nexport function isDone({ status }: { status: NonNullable<Wire["status"]> }) {\n  return status === "done";\n}\n',
        },
      ],
      focusPath: "consumer.ts",
      expectedCount: 1,
    },
  ],
} as const satisfies RuleDocumentation;
