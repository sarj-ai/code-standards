/** @fileoverview require-camelcase-properties — the documentation and executable examples of `@sarj/require-camelcase-properties`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_CAMELCASE_PROPERTIES_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Require camelCase properties and member access outside recognizable external contracts.",
  rationale: "Keep application naming consistent while preserving the exact spelling that a wire format or third-party API requires.",
  remediation: "Rename application properties to camelCase. Use a declared contract type at a wire boundary. When the rule cannot see the contract, as with URL query keys, quote the name: `{ 'user_id': id }`, `row['user_id']`.",
  category: "style",
  autofix: "safe",
  requiresTypeInformation: false,
  limitations: [
    "The rule recognizes generated-path imports and package-shaped type imports on annotations, assertions, and satisfies expressions. It also recognizes directly returned literals with explicit contract types. The rule uses only the current file and leaves inferred return types and unresolved module aliases for you to quote.",
    "Other recognized boundaries include React DayPicker class maps, object arguments to native URLSearchParams, and literal JSON payloads in native fetch request bodies.",
    "The rule checks lower snake_case identifier keys and dot access. It skips computed, numeric, symbol, private, and PascalCase property names, along with generated files and bundles bearing the Oxlint upstream generator banner.",
    "Automatic renaming is limited to an unused private interface or object type alias without heritage, exports, collisions, polymorphic this, computed/indexed keys, merged declarations, or eval. Runtime objects, referenced types and protocol boundaries remain manual.",
  ],
  examples: [
    {
      id: "camelcase-application-shape",
      title: "Use camelCase for an application-facing return shape",
      outcome: "no-match",
      files: [{ path: "src/calls-date-range.ts", source: "export function range(): { dateFrom: string; dateTo: string } { return { dateFrom: '', dateTo: '' }; }" }],
      focusPath: "src/calls-date-range.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "snake-case-application-shape",
      title: "Use application casing on an application return type",
      outcome: "match",
      files: [{ path: "src/calls-date-range.ts", source: "export function range(): { date_from: string; date_to: string } { return { dateFrom: '', dateTo: '' }; }" }],
      focusPath: "src/calls-date-range.ts",
      expectedCount: 2,
      public: true,
    },
    {
      id: "typed-wire-boundary",
      title: "Preserve an imported wire type's field spelling",
      outcome: "no-match",
      files: [
        { path: "src/generated/contracts.ts", source: "export interface Account { user_id: string }" },
        { path: "src/adapter.ts", source: "import type { Account } from './generated/contracts.js';\nexport function toUser(account: Account) { return { userId: account.user_id }; }" },
      ],
      focusPath: "src/adapter.ts",
      expectedCount: 0,
    },
    {
      id: "quoted-query-key",
      scenarioId: "query-key",
      title: "Quote a URL query key",
      outcome: "no-match",
      files: [{ path: "src/filters.ts", source: "export function userIds(filters: Record<string, string>) { return filters['user_ids']; }" }],
      focusPath: "src/filters.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unquoted-query-key",
      scenarioId: "query-key",
      title: "Read a URL query key with a dot",
      outcome: "match",
      files: [{ path: "src/filters.ts", source: "export function userIds(filters: Record<string, string>) { return filters.user_ids; }" }],
      focusPath: "src/filters.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "safe-autofix",
      title: "Apply the proven automatic correction",
      outcome: "match",
      files: [{ path: "src/autofix-example.ts", source: "export {}; interface Local { user_id: string }" }],
      fixedFiles: [{ path: "src/autofix-example.ts", source: "export {}; interface Local { userId: string }" }],
      focusPath: "src/autofix-example.ts",
      expectedCount: 1,
    },
  ],
} as const satisfies RuleDocumentation;
