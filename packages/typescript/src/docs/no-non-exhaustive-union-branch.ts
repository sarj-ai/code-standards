/** @fileoverview no-non-exhaustive-union-branch — the documentation and executable examples of `@sarj/no-non-exhaustive-union-branch`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_NON_EXHAUSTIVE_UNION_BRANCH_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Handle every member of a finite union explicitly instead of absorbing remaining variants in a fallback branch.",
  rationale: "A chained ternary or if/else-if chain with a catch-all fallback hides which finite union variants fall into the final branch, so adding a new union member silently routes to the fallback instead of failing at compile time.",
  remediation: "Replace the chain with a total `Record<Union, Value>` lookup table or an exhaustive `switch` statement ending with an `assertNever` witness.",
  category: "correctness",
  requiresTypeInformation: true,
  limitations: [
    "Requires type information and inspects outermost chained ternaries, `if / else if / else` chains, and sequential early-return `if` guards that compare the same pure identifier or static member path via `===` across at least two branches.",
    "Only fires when the subject's un-narrowed type is a finite literal union of between 3 and 16 non-nullish members and the fallback branch silently absorbs at least one unnamed literal member.",
    "Exempts single-branch boolean or presence predicates, two-member unions, sparse nullish or boolean-false fallback projections (`null` / `undefined` / `false` / bare `return;` with two or more unhandled members), open `string`/`number` types, and fallback branches that throw or contain a `never` witness.",
  ],
  examples: [
    {
      id: "ternary-absorbs-variant",
      scenarioId: "non-exhaustive-union-branch",
      title: "A chained ternary silently absorbs an unnamed union member",
      outcome: "match",
      files: [
        {
          path: "label.ts",
          source: "type Locale = 'ar' | 'en' | 'ur';\nexport const localeName = (locale: Locale): string =>\n  locale === 'ar' ? 'Arabic' : locale === 'ur' ? 'Urdu' : 'English';",
        },
      ],
      focusPath: "label.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "total-record-lookup",
      scenarioId: "non-exhaustive-union-branch",
      title: "A total record maps every union member explicitly",
      outcome: "no-match",
      files: [
        {
          path: "label.ts",
          source: "type Locale = 'ar' | 'en' | 'ur';\nconst LOCALE_NAMES = { ar: 'Arabic', en: 'English', ur: 'Urdu' } as const satisfies Record<Locale, string>;\nexport const localeName = (locale: Locale): string => LOCALE_NAMES[locale];",
        },
      ],
      focusPath: "label.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
