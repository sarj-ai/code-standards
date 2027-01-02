/** @fileoverview no-fixed-point-currency — the documentation and executable examples of `@sarj/no-fixed-point-currency`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_FIXED_POINT_CURRENCY_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Format money with `Intl.NumberFormat`, not a currency sign beside `toFixed()`.",
  rationale: "`toFixed()` writes no thousands separators and leaves the minus sign on the number. A template such as `$${total.toFixed(2)}` therefore shows $1234567.50 for a large amount and $-3.20 for a credit, and it looks different from amounts that go through the app's formatter.",
  remediation: "Call the app's shared money formatter, or `Intl.NumberFormat` with the interface's locale, `style: \"currency\"`, the currency and the fraction digits you need. There is no autofix because the text changes and `Intl` can round a half differently: 1.005 is $1.00 through `toFixed(2)` and $1.01 through `Intl`.",
  category: "correctness",
  limitations: [
    "Reports a `toFixed()` call whose text stands directly beside a currency sign, code, Arabic currency word after the number, or adjacent currency expression (bilingual ternary, constant currency binding/lookup table, or `currency`/`currencyCode`/`currencySymbol` identifier/property) in a template, a `+` concatenation or JSX children. The codes are SAR, USD, EUR, GBP, AED, KWD, BHD, QAR, OMR, EGP and JOD, and the Arabic words for riyal and dollar.",
    "Does not follow arbitrary helper functions or currencies rendered in a separate element.",
    "Skips scaled amounts such as `$1.2M`, exchange rates such as `1 USD = SAR 3.75` and `EUR/USD 1.08`, tests, stories, scripts, generated files, modules that import `node:` packages, and `.ts` or `.js` files of packages without a frontend framework, including HTML pages built there as strings.",
  ],
  examples: [
    {
      id: "sign-beside-fixed-point",
      title: "A refund reads $-3.20 and a large total has no separators",
      outcome: "match",
      files: [{ path: "src/total.tsx", source: "export function Total({ usd }: { usd: number }) { return <p>{`$${usd.toFixed(2)}`}</p>; }" }],
      focusPath: "src/total.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "currency-formatter",
      title: "The formatter places the sign and the separators",
      outcome: "no-match",
      files: [{ path: "src/total.tsx", source: "const USD = new Intl.NumberFormat(\"en-US\", { style: \"currency\", currency: \"USD\" });\nexport function Total({ usd }: { usd: number }) { return <p>{USD.format(usd)}</p>; }" }],
      focusPath: "src/total.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
