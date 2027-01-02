/** @fileoverview no-word-boundary-beside-non-ascii-letter — the documentation and executable examples of `@sarj/no-word-boundary-beside-non-ascii-letter`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_WORD_BOUNDARY_BESIDE_NON_ASCII_LETTER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not put `\\b` beside an Arabic or other non-ASCII letter in a regular expression.",
  rationale:
    "In JavaScript, `\\b` is the edge between a word character and any other character, and only A-Z, a-z, 0-9 and _ are word characters. This stays so with the `u` flag. For `\\b` an Arabic letter is no different from a space, so `/\\bنعم\\b/` does not match the reply \"نعم\". Nothing fails: the Arabic words in the list are never recognised, while the English ones work.",
  remediation:
    "Use `(?<![\\p{L}\\p{N}_]\\p{M}*)` before the word and `(?!\\p{M}*[\\p{L}\\p{N}_])` after it, and add the `u` flag. `\\p{M}*` passes over vowel marks, so \"لم\" is not found inside \"لمَّا\". English words keep the edges that `\\b` gave them. A word with marks between its letters still differs from the same word without them, so remove marks first when the text may have them. Then test one Arabic reply, because the expression starts to match text that it ignored before.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Checks regular expression literals and `RegExp` calls whose pattern is one fixed string or a constant that holds one. A pattern joined with `+` or built from a template with values is not read.",
    "A class counts when it names a non-ASCII letter or digit, such as `[0-9٠-٩]`, or a script, such as `\\p{Script=Arabic}`. `\\p{L}` and negated classes other than `[^\\x00-\\x7F]` do not count.",
    "A change from a Latin letter or digit to an Arabic letter, such as `\\d\\bريال`, is allowed, because `\\b` does find it.",
    "Skips expressions with the `v` flag, whose nested classes the rule does not read, and patterns of more than 10,000 characters or 100 nested groups.",
  ],
  examples: [
    {
      id: "unicode-lookarounds",
      scenarioId: "arabic-answer",
      title: "Both answers are recognised",
      outcome: "no-match",
      files: [{
        path: "src/is-yes.ts",
        source: `export function isYes(reply: string): boolean {
  return /(?<![\\p{L}\\p{N}_]\\p{M}*)(?:yes|نعم)(?!\\p{M}*[\\p{L}\\p{N}_])/iu.test(reply);
}`,
      }],
      focusPath: "src/is-yes.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "ascii-boundary",
      scenarioId: "arabic-answer",
      title: "The Arabic answer is never recognised",
      outcome: "match",
      files: [{
        path: "src/is-yes.ts",
        source: `export function isYes(reply: string): boolean {
  return /\\b(?:yes|نعم)\\b/iu.test(reply);
}`,
      }],
      focusPath: "src/is-yes.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
