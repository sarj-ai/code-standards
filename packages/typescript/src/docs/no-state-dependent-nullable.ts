/** @fileoverview no-state-dependent-nullable — the documentation and executable examples of `@sarj/no-state-dependent-nullable`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_STATE_DEPENDENT_NULLABLE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use a discriminated union instead of checking that a tag-coupled nullable field is present.",
  rationale:
    "When a consumer narrows a closed literal tag (`status`, `kind`, `type`, `authorizationSource`) and still has to check whether a payload field is `null` or `undefined` — either throwing when it is missing or guarding a different nullable field per tag branch — the type allows impossible tag/payload combinations and pushes runtime null checks onto every caller.",
  remediation:
    "Replace the flat object with a discriminated union keyed by the tag field so each variant declares only the non-nullable fields valid in that state. Narrowing on the tag then proves the payload is present at compile time without extra null checks.",
  category: "correctness",
  requiresTypeInformation: true,
  limitations: [
    "Requires type information (`tsrs`) and checks only non-test, non-generated files outside Zod `.refine`/`.superRefine` callbacks (which `@sarj/no-zod-state-dependent-nullable` covers).",
    "Reports tag-gated built-in error throws (`Error`, `TypeError`, `RangeError`, `AssertionError`) in direct conjunctions (`if (x.tag === LIT && x.field == null) throw new Error(...)`), disjunction guards (`if (x.tag !== LIT || x.field == null) throw new Error(...)`), nested `if` / `switch` cases, and throws after early-exit guards, only when `x.tag` is a non-nullish closed string/number/bigint literal union of 2–32 members and `x.field` still includes `null` or `undefined` after tag narrowing. Custom domain error classes and factory calls stay silent so business-rule preconditions are not misclassified.",
    "Reports multi-tag nullable payload dispatches (`if / else if / else`, sibling `if` guards, early-exit continuations, or `switch (x.tag)`) only when at least two distinct literal tag values (or both polarities of a non-nullish `boolean` outcome flag) guard or unwrap (`if (x.field)`, `x.field ?? fallback`, optional chaining `x.field?.prop` / `x.field?.()`, or explicit nullish ternary `x.field === null ? ... : ...`) at least two distinct payload fields that remain nullable or optional under their respective branches.",
    "Bare truthiness guards (`if (x.field)` / `if (!x.field)`) abstain when the field type includes `boolean`, `number`, or `bigint`, since falsy checks on scalars can be intentional value tests rather than absence checks.",
    "Abstains on subjects that are already discriminated unions on the checked tag (including boolean discriminated unions such as `{ ok: true; ... } | { ok: false; ... }`, even when individual variants carry legitimately optional fields), single-branch plain `boolean` throw guards, open `string`/`number` tags, `any`/`unknown` fields, shadowed local bindings, and branches separated by mutations of the subject.",
  ],
  examples: [
    {
      id: "tag-guarded-null-throw",
      title: "Reject a tag-gated null throw on a flat config",
      outcome: "match",
      files: [
        {
          path: "src/config.ts",
          source:
            'interface RuntimeConfig {\n' +
            '  authorizationSource: "policy" | "postgres";\n' +
            '  databaseUrl?: string;\n' +
            '}\n' +
            'export function connect(config: RuntimeConfig): string {\n' +
            '  if (config.authorizationSource === "postgres") {\n' +
            '    if (!config.databaseUrl) throw new Error("Database is not configured");\n' +
            '    return config.databaseUrl;\n' +
            '  }\n' +
            '  return "policy";\n' +
            '}\n',
        },
      ],
      focusPath: "src/config.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "discriminated-union-config",
      title: "Accept a discriminated union where the payload is required in its variant",
      outcome: "no-match",
      files: [
        {
          path: "src/config.ts",
          source:
            'type RuntimeConfig =\n' +
            '  | { authorizationSource: "policy" }\n' +
            '  | { authorizationSource: "postgres"; databaseUrl: string };\n' +
            'export function connect(config: RuntimeConfig): string {\n' +
            '  if (config.authorizationSource === "postgres") {\n' +
            '    return config.databaseUrl;\n' +
            '  }\n' +
            '  return "policy";\n' +
            '}\n',
        },
      ],
      focusPath: "src/config.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "multi-tag-nullable-dispatch",
      scenarioId: "dispatch",
      title: "Reject multi-tag dispatch guarding distinct nullable payloads",
      outcome: "match",
      files: [
        {
          path: "src/events.ts",
          source:
            'interface LiveEvent {\n' +
            '  type: "navigate" | "sms" | "status";\n' +
            '  route?: string;\n' +
            '  message?: string;\n' +
            '}\n' +
            'export function handle(event: LiveEvent): string {\n' +
            '  if (event.type === "navigate" && event.route !== undefined) return event.route;\n' +
            '  if (event.type === "sms" && event.message !== undefined) return event.message;\n' +
            '  return "";\n' +
            '}\n',
        },
      ],
      focusPath: "src/events.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "discriminated-union-dispatch",
      scenarioId: "dispatch",
      title: "Accept a discriminated union where each event variant carries its required payload",
      outcome: "no-match",
      files: [
        {
          path: "src/events.ts",
          source:
            'type LiveEvent =\n' +
            '  | { type: "navigate"; route: string }\n' +
            '  | { type: "sms"; message: string }\n' +
            '  | { type: "status" };\n' +
            'export function handle(event: LiveEvent): string {\n' +
            '  if (event.type === "navigate") return event.route;\n' +
            '  if (event.type === "sms") return event.message;\n' +
            '  return "";\n' +
            '}\n',
        },
      ],
      focusPath: "src/events.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
