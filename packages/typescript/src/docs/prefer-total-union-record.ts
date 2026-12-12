/** @fileoverview prefer-total-union-record — the documentation and executable examples of `@sarj/prefer-total-union-record`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_TOTAL_UNION_RECORD_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Declare a total record for closed registries indexed by a finite string union.",
  rationale: "A string index or `Partial<Record<Union, Value>>` permits a static lookup table to omit a union member silently, so adding a new state never triggers a compile error.",
  remediation: "Use `satisfies Record<Key, Value>` (or `Record<Key, Value | undefined>` when some keys are intentionally empty) with the domain union, and supply an explicit entry for each member.",
  category: "correctness",
  requiresTypeInformation: true,
  limitations: [
    "Checks module-level (including directly exported) `const` object literals with a built-in `Record<string, V>`, string index signature, or `Partial<Record<Union, V>>` annotation and fixed non-empty initializer keys.",
    "Exempts empty mutable accumulators (`= {}`), function parameters, spreads, writes, and `Record<string, V>` tables with open-string lookups, whole-table uses, optional accesses, or calls through the table.",
    "After ignoring null and undefined, every key union must resolve to between 2 and 64 string literals.",
  ],
  examples: [
    { id: "total-record-before", scenarioId: "total-record", title: "A string index permits a missing state", outcome: "match", files: [{ path: "label.ts", source: "import type { State } from './states.js';\nconst LABELS: Record<string, string> = { failed: 'Failed', passed: 'Passed' };\nexport const label = (state: State) => LABELS[state] ?? 'Pending';" }, { path: "states.ts", source: "export type State = 'failed' | 'passed' | 'running';" }], focusPath: "label.ts", expectedCount: 1, public: true },
    { id: "total-record-after", scenarioId: "total-record", title: "A total record requires every state", outcome: "no-match", files: [{ path: "label.ts", source: "import type { State } from './states.js';\nconst LABELS = { failed: 'Failed', passed: 'Passed', running: 'Pending' } as const satisfies Record<State, string>;\nexport const label = (state: State) => LABELS[state];" }, { path: "states.ts", source: "export type State = 'failed' | 'passed' | 'running';" }], focusPath: "label.ts", expectedCount: 0, public: true },
    { id: "partial-record-before", scenarioId: "partial-record", title: "A partial record silently allows new union members to be omitted", outcome: "match", files: [{ path: "label.ts", source: "import type { State } from './states.js';\nexport const NOTES: Partial<Record<State, string>> = { failed: 'Retry required' };" }, { path: "states.ts", source: "export type State = 'failed' | 'passed' | 'running';" }], focusPath: "label.ts", expectedCount: 1, public: true },
    { id: "partial-record-after", scenarioId: "partial-record", title: "A total nullable record forces an explicit entry for every union member", outcome: "no-match", files: [{ path: "label.ts", source: "import type { State } from './states.js';\nexport const NOTES = { failed: 'Retry required', passed: undefined, running: undefined } as const satisfies Record<State, string | undefined>;" }, { path: "states.ts", source: "export type State = 'failed' | 'passed' | 'running';" }], focusPath: "label.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
