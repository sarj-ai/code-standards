/** @fileoverview prefer-total-union-record — the documentation and executable examples of `@sarj/prefer-total-union-record`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_TOTAL_UNION_RECORD_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Declare a total record for closed registries indexed by a finite string union.",
  rationale: "A string index or `Partial<Record<Union, Value>>` permits a static lookup table to omit a union member silently, so adding a new state never triggers a compile error.",
  remediation: "Use `satisfies Record<Key, Value>` (or `Record<Key, Value | undefined>` when some keys are intentionally empty) with the domain union, and supply an explicit entry for each member.",
  category: "correctness",
  requiresTypeInformation: true,
  autofix: "safe",
  limitations: [
    "Checks module-level (including directly exported) `const` object literals with a built-in `Record<string, V>`, string index signature, or `Partial<Record<Union, V>>` annotation and fixed non-empty initializer keys. A `Record<string, V>` annotation also counts when its initializer says `satisfies Partial<Record<Union, V>>`; without that annotation TypeScript already rejects a lookup of a missing key.",
    "Exempts empty mutable accumulators (`= {}`), function parameters, spreads, writes, and `Record<string, V>` tables with open-string lookups, whole-table uses, optional accesses, or calls through the table.",
    "After ignoring null and undefined, every key union must resolve to between 2 and 64 string literals.",
    "Safe autofix runs only when every union key is already present with no missing or extra keys, the binding is non-exported, and the rewritten type annotation contains no comments. For `Record<string, V>` and `{ [k: string]: V }`, it substitutes the key union alias only when that non-generic alias is in scope at the annotation and resolves to the exact same type symbol (and `Record`, plus `Readonly` for readonly index signatures, is unshadowed). For `Partial<Record<K, V>>`, `Readonly<Partial<Record<K, V>>>`, and `Partial<Readonly<Record<K, V>>>`, it unwraps `Partial<...>` while preserving built-in `Readonly<...>` only when no `typeof` query or mutable/exported local alias references the table and no initializer property value permits `undefined` unless `V` already allows `undefined`.",
  ],
  examples: [
    { id: "total-record-before", scenarioId: "total-record", title: "A string index permits a missing state", outcome: "match", files: [{ path: "label.ts", source: "import type { State } from './states.js';\nconst LABELS: Record<string, string> = { failed: 'Failed', passed: 'Passed' };\nexport const label = (state: State) => LABELS[state] ?? 'Pending';" }, { path: "states.ts", source: "export type State = 'failed' | 'passed' | 'running';" }], focusPath: "label.ts", expectedCount: 1, public: true },
    { id: "total-record-after", scenarioId: "total-record", title: "A total record requires every state", outcome: "no-match", files: [{ path: "label.ts", source: "import type { State } from './states.js';\nconst LABELS = { failed: 'Failed', passed: 'Passed', running: 'Pending' } as const satisfies Record<State, string>;\nexport const label = (state: State) => LABELS[state];" }, { path: "states.ts", source: "export type State = 'failed' | 'passed' | 'running';" }], focusPath: "label.ts", expectedCount: 0, public: true },
    { id: "partial-record-before", scenarioId: "partial-record", title: "A partial record silently allows new union members to be omitted", outcome: "match", files: [{ path: "label.ts", source: "import type { State } from './states.js';\nexport const NOTES: Partial<Record<State, string>> = { failed: 'Retry required' };" }, { path: "states.ts", source: "export type State = 'failed' | 'passed' | 'running';" }], focusPath: "label.ts", expectedCount: 1, public: true },
    { id: "partial-record-after", scenarioId: "partial-record", title: "A total nullable record forces an explicit entry for every union member", outcome: "no-match", files: [{ path: "label.ts", source: "import type { State } from './states.js';\nexport const NOTES = { failed: 'Retry required', passed: undefined, running: undefined } as const satisfies Record<State, string | undefined>;" }, { path: "states.ts", source: "export type State = 'failed' | 'passed' | 'running';" }], focusPath: "label.ts", expectedCount: 0, public: true },
    {
      id: "complete-string-record-before",
      scenarioId: "complete-string-record",
      title: "Tighten a complete string-indexed lookup table to its key union",
      outcome: "match",
      files: [
        { path: "label.ts", source: "import type { State } from './states.js';\nconst LABELS: Record<string, string> = { failed: 'Failed', passed: 'Passed' };\nexport const label = (state: State) => LABELS[state];" },
        { path: "states.ts", source: "export type State = 'failed' | 'passed';" },
      ],
      fixedFiles: [
        { path: "label.ts", source: "import type { State } from './states.js';\nconst LABELS: Record<State, string> = { failed: 'Failed', passed: 'Passed' };\nexport const label = (state: State) => LABELS[state];" },
      ],
      focusPath: "label.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "complete-string-record-after",
      scenarioId: "complete-string-record",
      title: "Use the finite key union directly on the complete lookup table",
      outcome: "no-match",
      files: [
        { path: "label.ts", source: "import type { State } from './states.js';\nconst LABELS: Record<State, string> = { failed: 'Failed', passed: 'Passed' };\nexport const label = (state: State) => LABELS[state];" },
        { path: "states.ts", source: "export type State = 'failed' | 'passed';" },
      ],
      focusPath: "label.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "complete-partial-record-before",
      scenarioId: "complete-partial-record",
      title: "Unwrap Partial on a complete non-exported lookup table",
      outcome: "match",
      files: [
        { path: "label.ts", source: "import type { State } from './states.js';\nconst LABELS: Readonly<Partial<Record<State, string>>> = {\n  failed: 'Failed',\n  passed: 'Passed',\n};\nexport const label = (state: State) => LABELS[state];" },
        { path: "states.ts", source: "export type State = 'failed' | 'passed';" },
      ],
      fixedFiles: [
        { path: "label.ts", source: "import type { State } from './states.js';\nconst LABELS: Readonly<Record<State, string>> = {\n  failed: 'Failed',\n  passed: 'Passed',\n};\nexport const label = (state: State) => LABELS[state];" },
      ],
      focusPath: "label.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "complete-partial-record-after",
      scenarioId: "complete-partial-record",
      title: "Keep the total readonly record directly",
      outcome: "no-match",
      files: [
        { path: "label.ts", source: "import type { State } from './states.js';\nconst LABELS: Readonly<Record<State, string>> = {\n  failed: 'Failed',\n  passed: 'Passed',\n};\nexport const label = (state: State) => LABELS[state];" },
        { path: "states.ts", source: "export type State = 'failed' | 'passed';" },
      ],
      focusPath: "label.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
