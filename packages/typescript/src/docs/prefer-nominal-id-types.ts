/** @fileoverview prefer-nominal-id-types — the documentation and executable examples of `@sarj/prefer-nominal-id-types`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_NOMINAL_ID_TYPES_DOCUMENTATION = {
  defaultLevel: "error",
  summary:
    "Distinguish identifier roles sharing primitive types at callable boundaries.",
  rationale:
    "Two identifier roles represented by the same primitive accept each other's values, so swapped arguments survive type checking. Transparent aliases do not prevent this.",
  remediation:
    "Introduce distinct branded identifier types at a validated domain boundary and use them in the callable contract. Keep wire representations primitive until validation; suppress a required external signature locally with a reason.",
  category: "correctness",
  autofix: "safe",
  limitations: [
    "Automatic fixes only copy two existing distinct exported string-brand parameter types from a sole public overload into its empty ordinary implementation. The complete module must contain only those two nongeneric brands and the overload/implementation pair; comments, imports, additional declarations, defaults/rest/optional parameters and all operational bodies remain manual.",
    "The interchangeable-roles profile requires two distinct Id/Ids or _id/_ids roles with the same proven string, number, or homogeneous array carrier. Plural names require array carriers. Scalars and arrays remain distinct. Object parameters, destructuring, tuples, inferred types and generic aliases are not checked.",
    "A scalar id parameter can take its role from a singular ID field in a direct call argument, as in send({ userId: id, ...toTeamQuery(teamId) }). The named ID parameter must be read exactly once, in that object, under its own role or as the sole argument of a spread call.",
    "A spread helper must be a named import whose original name contains the role as a word, or a function declaration with an explicit object return type listing that ID field. The rule does not follow intermediate objects or verify what an imported helper returns or overwrites.",
    "This inference checks stable parameters in non-overloaded function declarations, methods of class declarations and functions assigned directly to unannotated variables. It skips pairs where either parameter defaults to the other or one normalized role ends with the other, such as currentGroupId and groupId. Type-only wrappers around reads and spread calls are transparent.",
    "A single raw ID parameter also qualifies in an interface or object type whose other fields or callables use the same role with a matching local brand. The brand must be a primitive intersected with a required unique-symbol field or the output of a proven local branded Zod schema.",
    "Primitive carriers follow only scope-correct file-local transparent aliases, up to 16 levels. Intersections, imported types and ambiguous declarations do not establish primitive carriers.",
    "With type information, a private top-level function can also reuse a local or imported TeamId for a teamId: string parameter. Every reference must call the function directly with an identifier of that exact type at that position. The alias must reject plain strings and intersect string with one required field whose key or value is a unique symbol.",
    "The helper must read the ID once in a literal comparison, string concatenation or a call accepting a fixed string at that position. The check skips overloads, generics, explicit or inferred type predicates, non-identifier parameters, optional IDs, spread arguments and escaping references.",
    "Generated files and request, trace, span, correlation, process, thread, timeout and interval identifiers are excluded. Raw wire object schemas are not callable boundaries; required external callable signatures need a local suppression. API and adapter paths are not blanket-excluded.",
  ],
  examples: [
    {
      id: "established-organization-id",
      scenarioId: "shared-identifier-contract",
      title: "Use the same identifier brand throughout the service contract",
      outcome: "match",
      files: [{ path: "src/organizations.ts", source: "type OrganizationId = string & { readonly organization: unique symbol }; interface Organizations { load: (organizationId: string) => void; update: (input: { organizationId: OrganizationId }) => void }" }],
      focusPath: "src/organizations.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "reused-organization-id",
      scenarioId: "shared-identifier-contract",
      title: "Keep the same nominal role in both methods",
      outcome: "no-match",
      files: [{ path: "src/organizations.ts", source: "type OrganizationId = string & { readonly organization: unique symbol }; interface Organizations { load: (organizationId: OrganizationId) => void; update: (input: { organizationId: OrganizationId }) => void }" }],
      focusPath: "src/organizations.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "safe-autofix",
      title: "Reuse the existing public overload's identifier brands",
      outcome: "match",
      files: [
        {
          path: "src/ids.ts",
          source:
            "export type AccountId = string & { readonly account: unique symbol }; export type InvoiceId = string & { readonly invoice: unique symbol }; export function load(accountId: AccountId, invoiceId: InvoiceId): void; export function load(accountId: string, invoiceId: string): void {}",
        },
      ],
      fixedFiles: [
        {
          path: "src/ids.ts",
          source:
            "export type AccountId = string & { readonly account: unique symbol }; export type InvoiceId = string & { readonly invoice: unique symbol }; export function load(accountId: AccountId, invoiceId: InvoiceId): void; export function load(accountId: AccountId, invoiceId: InvoiceId): void {}",
        },
      ],
      focusPath: "src/ids.ts",
      expectedCount: 1,
    },
    {
      id: "raw-identifiers",
      title: "Do not accept interchangeable identifiers",
      outcome: "match",
      files: [
        {
          path: "src/store.ts",
          source:
            "function load(accountId: string, invoiceId: string): void {}",
        },
      ],
      focusPath: "src/store.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "branded-identifiers",
      title: "Distinguish domain identifiers",
      outcome: "no-match",
      files: [
        {
          path: "src/store.ts",
          source:
            "type AccountId = string & { readonly account: unique symbol }; type InvoiceId = string & { readonly invoice: unique symbol }; function load(accountId: AccountId, invoiceId: InvoiceId): void {}",
        },
      ],
      focusPath: "src/store.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
