/** @fileoverview require-camelcase-properties — the documentation and executable examples of `@sarj/require-camelcase-properties`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_CAMELCASE_PROPERTIES_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Require camelCase property names in declarations outside recognizable external contracts.",
  rationale: "Keep application naming consistent while preserving the exact spelling that a wire format or third-party API requires. Report the name at its declaration so one correction covers later reads.",
  remediation: "Rename application properties to camelCase. When an external contract fixes the name, quote it once in the type or schema, `{ 'user_id': string }`, and then read it with a dot: `row.user_id`.",
  category: "style",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "The rule checks lower snake_case identifier keys of type, interface and class members and of object literals. It skips quoted, computed, numeric, symbol, private, and PascalCase property names, along with generated files and bundles bearing the Oxlint upstream generator banner.",
    "Reads and renaming destructuring are never reported. Shorthand destructuring is, because it also names a local variable. Direct member assignments are checked in JavaScript, where the assignment may be the only declaration. TypeScript member assignments are excluded, including writes through any or open records. Constructor parameter properties are also outside this rule's coverage.",
    "An object literal is not reported when a written type covers it: on the variable, class property, parameter default or enclosing function, or in an assertion or satisfies expression. Types that accept any key, such as unknown, Record<string, unknown> or an index signature to unknown, and const assertions do not count. The rule uses only the current file and the outer type, so an imported type or a member type that accepts any key hides the names below it.",
    "Other recognized boundaries include React DayPicker class maps, object arguments to native URLSearchParams, literal JSON payloads in native fetch request bodies, and shorthand destructuring of values with a generated or package type.",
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
      id: "quoted-wire-type",
      scenarioId: "wire-type",
      title: "Quote the name once in the type, then read it with a dot",
      outcome: "no-match",
      files: [{ path: "src/user.ts", source: "interface UserRow { 'user_id': string }\nexport function userId(row: UserRow) { return row.user_id; }" }],
      focusPath: "src/user.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unquoted-wire-type",
      scenarioId: "wire-type",
      title: "Leave the name unquoted in the type",
      outcome: "match",
      files: [{ path: "src/user.ts", source: "interface UserRow { user_id: string }\nexport function userId(row: UserRow) { return row.user_id; }" }],
      focusPath: "src/user.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
