/** @fileoverview no-logical-or-fallback — the documentation and executable examples of `@sarj/no-logical-or-fallback`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_LOGICAL_OR_FALLBACK_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use nullish defaults or explicit falsy-value checks instead of logical OR fallbacks.",
  rationale: "Logical OR and logical OR assignment fall back for empty strings, zero, NaN and false as well as missing values. This hides which values should actually receive a default.",
  remediation: "Use ?? or ??= for null or undefined. If an empty string, zero, NaN or false needs special handling, test that condition explicitly and preserve the intended behavior.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Requires TypeScript type information and strict null checks. Reports non-nullable string, number or bigint value fallbacks and ||= assignments, including branded primitives and mixed primitive unions. Nullable inputs, including nullable booleans, remain owned by @typescript-eslint/prefer-nullish-coalescing; both rules are enabled in the managed strict config.",
    "Preserves non-nullable boolean aggregation, conditions, negations, left-hand && guards, and calls to the native unshadowed Boolean constructor, including erased TypeScript wrappers and globalThis/window/self access. Constant truthiness stays with no-unnecessary-condition. Unknown, any, unresolved generic, object-only and generated inputs are excluded. A ||= assignment still writes a value in a boolean context. Strings and comments are never scanned as code.",
    "Allows || 1 for a number or bigint that only divides, as in part / (total || 1) or an unexported const whose every use is a divisor, because ?? would keep the zero and divide by it. Any other fallback invents a divisor and is reported, as is a const that is also shown, counted or passed on.",
    "No automatic replacement is offered because replacing || or ||= with a nullish operator can change intentional falsy-value behavior. An assignment target may also have side effects.",
  ],
  references: ["https://typescript-eslint.io/rules/prefer-nullish-coalescing/"],
  examples: [
    { id: "logical-or-title", title: "Do not hide empty-string fallback behavior", outcome: "match", files: [{ path: "src/title.ts", source: 'export function title(value: string) { return value.trim() || "Untitled"; }' }], focusPath: "src/title.ts", expectedCount: 1, public: true },
    { id: "explicit-empty-title", title: "Preserve an intentional empty-string default", outcome: "no-match", files: [{ path: "src/title.ts", source: 'export function title(value: string) { const trimmed = value.trim(); return trimmed === "" ? "Untitled" : trimmed; }' }], focusPath: "src/title.ts", expectedCount: 0, public: true },
    { id: "logical-or-assignment", scenarioId: "logical-assignment", title: "Do not hide a zero-sentinel assignment", outcome: "match", files: [{ path: "src/frame.ts", source: 'export function schedule(frame: number, allocate: () => number) { frame ||= allocate(); return frame; }' }], focusPath: "src/frame.ts", expectedCount: 1, public: true },
    { id: "explicit-zero-assignment", scenarioId: "logical-assignment", title: "Preserve an intentional zero-sentinel assignment", outcome: "no-match", files: [{ path: "src/frame.ts", source: 'export function schedule(frame: number, allocate: () => number) { if (frame === 0) frame = allocate(); return frame; }' }], focusPath: "src/frame.ts", expectedCount: 0, public: true },
    { id: "displayed-divisor", scenarioId: "divisor-guard", title: "Do not show a divisor guard as the count", outcome: "match", files: [{ path: "src/stats.ts", source: 'export function stats(sum: number, rows: number[]) { const count = rows.length || 1; return { count, mean: sum / count }; }' }], focusPath: "src/stats.ts", expectedCount: 1, public: true },
    { id: "divisor-guard", scenarioId: "divisor-guard", title: "Guard a value that only divides", outcome: "no-match", files: [{ path: "src/stats.ts", source: 'export function stats(sum: number, rows: number[]) { const divisor = rows.length || 1; return { count: rows.length, mean: sum / divisor }; }' }], focusPath: "src/stats.ts", expectedCount: 0, public: true },
    { id: "boolean-aggregation", title: "Keep boolean OR", outcome: "no-match", files: [{ path: "src/access.ts", source: 'export function allowed(isAdmin: boolean, isOwner: boolean) { return isAdmin || isOwner; }' }], focusPath: "src/access.ts", expectedCount: 0, public: false },
  ],
} as const satisfies RuleDocumentation;
