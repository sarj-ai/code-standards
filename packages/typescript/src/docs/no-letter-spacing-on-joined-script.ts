/** @fileoverview no-letter-spacing-on-joined-script — the documentation and executable examples of `@sarj/no-letter-spacing-on-joined-script`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_LETTER_SPACING_ON_JOINED_SCRIPT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Disallow positive letter-spacing on text with joined Arabic letters.",
  rationale:
    "Arabic letters join inside a word. Letter-spacing pulls them apart, so the word looks broken. CSS Text says that browsers should not apply it to such scripts. Current Chrome and Firefox ignore it, but Safari applies it, and so does every browser on an iPhone that uses WebKit. The class therefore does nothing in some browsers and breaks the word in others. A reset such as `[dir=rtl] body { letter-spacing: 0 }` does not help, because a class on the element itself wins.",
  remediation:
    "Drop the class when the text is always Arabic. When the same element also shows English, write `ltr:tracking-wider`, which needs `dir` on the element or around it, or choose the class by the language. To stress Arabic text, use weight, size or color.",
  category: "correctness",
  limitations: [
    "The text must be in the file: JSX text, a string or a template, a branch of a condition, an earlier constant or `useMemo`, a bilingual helper call such as `t(\"مكالمة\", \"Call\")` or `t(ar, en)`, a prop or `children` passed to a local component at a call site in the same file, a property from a local `const` array mapped with `.map()` or `.flatMap()`, or an entry from a local `const` object whose key is static, selects a language/direction key on a language/direction record, or indexes an all-Arabic record. Text from other files, single-argument translation keys, and dynamic props without an Arabic call site in the file is not followed.",
    "Two letters must join. Digits, Latin text, single letters and words such as `دار`, whose letters never join, are not reported.",
    "`tracking-wide`, `tracking-wider`, `tracking-widest`, `tracking-[0.2em]`, `[letter-spacing:1px]` and an inline `letterSpacing` are read. A theme name such as `tracking-label`, a CSS variable, a class from a stylesheet and a constant inside `cn()` or a template are not.",
    "An element also passes its spacing to the native and `motion` elements inside it, unless one sets its own. Text inside another component is not followed, because that component may set its own spacing. A component that gets the class itself is expected to put it on its text.",
    "The rule stays silent for `ltr:` classes, next to a reset such as `rtl:tracking-normal`, and when a test that names a language or a direction chooses the class. It doesn't check that such a test picks the right side.",
    "A stylesheet can undo the class with `!important` or with a `:lang(ar)` rule outside the layers. The rule reads one file and can't see that, so it reports the class anyway.",
    "There is no autofix. `ltr:tracking-wider` changes the look where `dir` is not set.",
    "Generated files, tests and stories are excluded.",
  ],
  examples: [
    {
      id: "spaced-arabic",
      scenarioId: "label",
      title: "The spacing also reaches the Arabic label",
      outcome: "match",
      files: [
        {
          path: "src/call-label.tsx",
          source: "export function CallLabel({ isAr }) {\n  return <p className=\"text-xs tracking-wider\">{isAr ? \"مكالمة\" : \"Call\"}</p>;\n}",
        },
      ],
      focusPath: "src/call-label.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "spaced-english-only",
      scenarioId: "label",
      title: "Only left-to-right text is spaced",
      outcome: "no-match",
      files: [
        {
          path: "src/call-label.tsx",
          source: "export function CallLabel({ isAr }) {\n  return <p dir={isAr ? \"rtl\" : \"ltr\"} className=\"text-xs ltr:tracking-wider\">{isAr ? \"مكالمة\" : \"Call\"}</p>;\n}",
        },
      ],
      focusPath: "src/call-label.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
