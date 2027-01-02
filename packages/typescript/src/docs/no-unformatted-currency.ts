/** @fileoverview no-unformatted-currency — the documentation and executable examples of `@sarj/no-unformatted-currency`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNFORMATTED_CURRENCY_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Format money with `Intl.NumberFormat`, not a raw number or `String()` beside a currency.",
  rationale: "Converting a number directly into text with `String(amount)`, `toString()` or template interpolation drops thousands separators, drops trailing fraction digits, leaks binary floating-point tails and places a minus sign after the currency. A receipt or alert such as `SAR ${String(total)}` renders SAR 12345.5 instead of SAR 12,345.50 and SAR -50 instead of -SAR 50.00.",
  remediation: "Call the app's shared money formatter, or `Intl.NumberFormat` with an explicit locale, `style: \"currency\"`, the currency code and explicit fraction-digit bounds. There is no autofix because each surface chooses its own locale, currency display and rounding rule.",
  category: "correctness",
  limitations: [
    "Reports `String(value)`, base-10 `toString()` on a numeric expression, and expressions whose numeric type is visible locally (`number` annotations, local interface or type properties, numeric `const`/`let` initializers, `Math.*`, `Number`/`parseFloat`/`parseInt` and arithmetic) when standing directly beside a currency sign, ISO code (SAR, USD, EUR, GBP, AED, KWD, BHD, QAR, OMR, EGP, JOD), Arabic currency word, or adjacent currency expression (bilingual ternary, constant currency binding/lookup table, or `currency`/`currencyCode`/`currencySymbol` identifier/property) in a template, a `+` concatenation or JSX children.",
    "Does not inspect imported types across files for bare interpolations, does not follow custom helper functions, and leaves `toFixed()` to `@sarj/no-fixed-point-currency` so the two rules never double-report.",
    "Skips known non-negative integer values bounded below one thousand (including compact-scale fallbacks after a `>= 1000` return), scaled amounts such as `$1M` or `5 مليون ريال`, exchange rates, `$`-delimited password hashes, spreadsheet references, SQL positional placeholders and regex replacement templates, tests, stories, scripts, generated files, modules importing `node:` packages and non-frontend packages.",
  ],
  examples: [
    {
      id: "stringified-amount-beside-currency",
      title: "A stringified number drops separators and trailing decimals",
      outcome: "match",
      files: [{ path: "src/receipt.tsx", source: "export function Receipt({ total }: { total: number }) { return <p>{`Paid SAR ${String(total)}`}</p>; }" }],
      focusPath: "src/receipt.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "formatted-currency-amount",
      title: "A shared currency formatter adds separators, decimals and sign placement",
      outcome: "no-match",
      files: [{ path: "src/receipt.tsx", source: "const SAR = new Intl.NumberFormat(\"en-US\", { style: \"currency\", currency: \"SAR\" });\nexport function Receipt({ total }: { total: number }) { return <p>{`Paid ${SAR.format(total)}`}</p>; }" }],
      focusPath: "src/receipt.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
