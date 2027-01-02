/** @fileoverview no-short-arabic-weekday — the documentation and executable examples of `@sarj/no-short-arabic-weekday`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SHORT_ARABIC_WEEKDAY_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use `weekday: \"long\"` instead of `weekday: \"short\"` when formatting dates in Arabic.",
  rationale:
    "In Chromium and Node.js, `Intl.DateTimeFormat` with `weekday: \"short\"` and an Arabic locale prints the full weekday with its definite article (`الخميس`), matching `weekday: \"long\"`. On Safari and iOS, `weekday: \"short\"` drops the definite article (`خميس`), producing broken Arabic copy that developers testing in Chromium do not see.",
  remediation:
    "Pass `weekday: \"long\"` for Arabic locales. For bilingual formatters, branch the weekday style on language (for example, `weekday: lang === \"ar\" ? \"long\" : \"short\"`) or keep separate formatters for Arabic and English. There is no autofix because bilingual formatters must keep `\"short\"` for English while switching Arabic to `\"long\"`.",
  category: "correctness",
  limitations: [
    "Reports `Intl.DateTimeFormat` and `toLocaleDateString` / `toLocaleTimeString` / `toLocaleString` calls whose locale can resolve to an Arabic tag (`ar`, `ar-SA`, `ar-*`) and whose options set `weekday: \"short\"`.",
    "Follows string literals, conditionals, logical expressions, constant bindings, constant locale lookup tables, literal-union parameters, scoped type aliases, and same-file locale helper functions, as well as constant and spread option objects.",
    "Stays silent when the locale is narrowed to a non-Arabic branch, when a helper call passes a static non-Arabic argument, when `weekday` or the options object branches on the same language variable as the locale, when `weekday` is `\"long\"`, `\"narrow\"`, or dynamically computed, or when a trailing unknown spread or mutation can override `weekday`.",
    "Does not follow formatters or option tables across modules or inside array-callback transformations, and skips tests, stories, scripts, and generated files.",
  ],
  examples: [
    {
      id: "bilingual-short-weekday",
      title: "A bilingual formatter passes weekday short for Arabic too",
      outcome: "match",
      files: [{
        path: "src/format-date.ts",
        source: 'const LOCALES = { ar: "ar-SA-u-ca-gregory-nu-latn", en: "en-GB" } as const;\n\nexport function formatAppointment(date: Date, lang: "ar" | "en"): string {\n  return new Intl.DateTimeFormat(LOCALES[lang], {\n    weekday: "short",\n    day: "numeric",\n    month: "short",\n    timeZone: "Asia/Riyadh",\n  }).format(date);\n}\n',
      }],
      focusPath: "src/format-date.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "arabic-long-weekday",
      title: "Arabic uses weekday long while English keeps weekday short",
      outcome: "no-match",
      files: [{
        path: "src/format-date.ts",
        source: 'const LOCALES = { ar: "ar-SA-u-ca-gregory-nu-latn", en: "en-GB" } as const;\n\nexport function formatAppointment(date: Date, lang: "ar" | "en"): string {\n  return new Intl.DateTimeFormat(LOCALES[lang], {\n    weekday: lang === "ar" ? "long" : "short",\n    day: "numeric",\n    month: "short",\n    timeZone: "Asia/Riyadh",\n  }).format(date);\n}\n',
      }],
      focusPath: "src/format-date.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
