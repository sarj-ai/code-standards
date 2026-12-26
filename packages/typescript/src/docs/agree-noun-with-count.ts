/** @fileoverview agree-noun-with-count — the documentation and executable examples of `@sarj/agree-noun-with-count`. */

import type { RuleDocumentation } from "../documentation.js";

export const AGREE_NOUN_WITH_COUNT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Let the noun after a count agree with it, so that one item does not read \"1 rules\".",
  rationale:
    "`${rules.length} rules` looks right in every demo and reads \"1 rules\" for the first person who has one rule. Writing the plural by hand with `count === 1 ? \"\" : \"s\"` avoids that, but each copy gets it right or wrong on its own: `count > 1 ? \"s\" : \"\"` prints \"0 rule\", and the trick breaks as soon as the word changes to one such as \"reply\".",
  remediation:
    "Keep one helper per project, such as `counted(count, \"rule\")` and `counted(count, \"reply\", \"replies\")`, and print the result. When the count and the noun are separate elements, let the helper return only the noun.",
  category: "maintainability",
  limitations: [
    "A value counts as a count when its name says so: `.length`, `.size`, a name that ends in `Count` or `Total`, one that starts with `count`, `num`, `numberOf` or `total`, or one that repeats the printed plural, as in `${usage.calls} calls`. A duration such as `${maxAgeDays} days` is not a count. Formatting calls such as `String(...)` and `formatCount(...)` are looked through; other calls are not.",
    "Not reported when the file compares the same value with a number above zero, or orders it against another value, because a branch may then own the singular. A constant such as `MAX_ROWS` is not reported either.",
    "The noun is read as English: up to two describing words and then a word that ends in \"s\", \"people\" or \"children\".",
    "Text for the people who run the system is left alone: arguments of `console`, `log` and `logger` calls and of `Error` and `Exception` constructors.",
    "A suffix is not reported behind a variable noun or as a whole return value, which is what a plural helper looks like. Test, story, script and generated files are not read.",
  ],
  examples: [
    {
      id: "accepts-chosen-noun",
      title: "A helper chooses the noun",
      outcome: "no-match",
      files: [{
        path: "rule-summary.tsx",
        source: `import { counted } from "./counted";

export function RuleSummary({ rules }: { rules: readonly string[] }) {
  return <p>{counted(rules.length, "rule")}</p>;
}
`,
      }],
      focusPath: "rule-summary.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-fixed-plural",
      title: "A fixed plural, and a plural built from a suffix",
      outcome: "match",
      files: [{
        path: "rule-summary.tsx",
        source: `export function RuleSummary({ others, rules }: { others: number; rules: readonly string[] }) {
  return (
    <p title={\`and \${others} other\${others === 1 ? "" : "s"}\`}>
      {rules.length} rules
    </p>
  );
}
`,
      }],
      focusPath: "rule-summary.tsx",
      expectedCount: 2,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
