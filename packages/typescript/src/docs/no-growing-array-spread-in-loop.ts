/** @fileoverview no-growing-array-spread-in-loop — the documentation and executable examples of `@sarj/no-growing-array-spread-in-loop`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_GROWING_ARRAY_SPREAD_IN_LOOP_DOCUMENTATION = {
  summary:
    "Review repeated prefix copies of a growing fresh local array inside a loop.",
  rationale:
    "Repeatedly copying all accumulated elements can make append collection quadratic in the output size.",
  remediation:
    "Append into a fresh locally owned output when snapshot and observation semantics permit it.",
  category: "performance",
  defaultLevel: "error",
  requiresTypeInformation: true,
  references: [
    "https://github.com/dmmulroy/anti-slop/blob/13909c9e07590f5a85d93c62712259fe14a883f7/src/rules/no-reduce-accumulator-copy.ts",
  ],
  limitations: [
    "Checks a native-array for-of loop with a fresh local empty output and a straight-line prefix copy. Appended values must be plain elements or spreads of private const bindings initialized from dense, nonempty array literals. The body may initialize one of those bindings just before the assignment.",
    "Inputs come from parameters, imports or declarations, optionally through plain const aliases. The rule skips bounded inputs, retained snapshots, escaping or observed arrays, resets, and batches with unproved contents. Unicorn handles directly spread array literals and concat loops. The reducer rule handles accumulator copies in reduce callbacks.",
    "Also checks `M.set(k, [...(M.get(k) ?? []), x])` statements, and the same array inside `new Set(...)`, when `M` is a fresh local `new Map()` of the global Map and the keys are the same variable or plain property chain. The copy must repeat in a loop, either directly or through a synchronous local helper that is only called directly in the function that owns `M`.",
    "`M` may be read only after the outermost loop or last helper call that grows it, in the same function or a later non-hoisted closure that no outer loop can run during it. The rule skips other nested closures, literal loop inputs, seeded, shared or observed Maps, aliased buckets, and keys with calls or computed access.",
    "Corrections remain manual because appending can change iterator and array identity behavior.",
  ],
  examples: [
    {
      id: "copy-prefix",
      title: "Repeated spread copies the accumulated rows",
      outcome: "match",
      files: [
        {
          path: "src/rows.ts",
          source:
            "export function collect(input: string[], extra: string) { let rows: string[] = []; for (const row of input) { const batch: readonly [string, string] = [row, extra]; rows = [...rows, ...batch]; } return rows; }",
        },
      ],
      focusPath: "src/rows.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "append-rows",
      title: "Append into a fresh unobserved output",
      outcome: "no-match",
      files: [
        {
          path: "src/rows.ts",
          source:
            "export function collect(input: string[], extra: string) { const rows: string[] = []; for (const row of input) { const batch: readonly [string, string] = [row, extra]; rows.push(...batch); } return rows; }",
        },
      ],
      focusPath: "src/rows.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "copy-bucket",
      title: "Repeated spread copies a Map bucket",
      outcome: "match",
      files: [
        {
          path: "src/groups.ts",
          source:
            "export function group(input: { kind: string }[]) { const groups = new Map<string, { kind: string }[]>(); for (const row of input) { groups.set(row.kind, [...(groups.get(row.kind) ?? []), row]); } return groups; }",
        },
      ],
      focusPath: "src/groups.ts",
      expectedCount: 1,
      public: false,
    },
    {
      id: "append-bucket",
      title: "Append to the Map bucket in place",
      outcome: "no-match",
      files: [
        {
          path: "src/groups.ts",
          source:
            "export function group(input: { kind: string }[]) { const groups = new Map<string, { kind: string }[]>(); for (const row of input) { const bucket = groups.get(row.kind); if (bucket) bucket.push(row); else groups.set(row.kind, [row]); } return groups; }",
        },
      ],
      focusPath: "src/groups.ts",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
