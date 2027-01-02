/** @fileoverview no-manual-currency-format — the documentation and executable examples of `@sarj/no-manual-currency-format`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_MANUAL_CURRENCY_FORMAT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Format money with `Intl.NumberFormat` and `style: \"currency\"`, not a currency sign beside `toLocaleString()` or a plain number formatter.",
  rationale:
    "Gluing a currency prefix such as `SAR ` or `$` in front of `amount.toLocaleString(\"en-US\")` or a plain `Intl.NumberFormat` puts a minus sign after the currency (`SAR -1,250.00` instead of `-SAR 1,250.00`). Omitting fraction-digit options also falls back to `Intl`'s decimal defaults (`minimumFractionDigits: 0`, `maximumFractionDigits: 3`), so half a riyal prints `1,250.5 ريال` and a fractional rate prints three digits (`1,250.123 ريال`).",
  remediation:
    "Call the app's shared money formatter, or `Intl.NumberFormat` with an explicit locale, `style: \"currency\"`, the currency code and explicit fraction-digit bounds. If a surface intentionally formats a currency suffix in plain decimal form, set `minimumFractionDigits` and `maximumFractionDigits` (or round whole-unit integers with `Math.round()`). If a currency prefix must stay separate, split the sign before the currency with `Math.abs()` or `signDisplay: \"never\"`. There is no autofix because each surface chooses its own locale, currency display and rounding.",
  category: "correctness",
  limitations: [
    "Reports `value.toLocaleString(...)`, `new Intl.NumberFormat(...).format(value)` and local immutable `Intl.NumberFormat` constants placed directly (or through local single-assigned `const` string bindings) beside a currency sign, ISO code (SAR, USD, EUR, GBP, AED, KWD, BHD, QAR, OMR, EGP, JOD), Arabic currency word, or adjacent currency expression (bilingual ternary, constant currency binding/lookup table, or `currency`/`currencyCode`/`currencySymbol` identifier/property) in a template, a `+` concatenation or JSX children.",
    "Skips calls that already set `style: \"currency\"`, `style: \"percent\"` or `style: \"unit\"`, date or time option objects, `new Date(...)`/string/array literals or directly annotated non-numeric receivers, `$...$` math delimiters, and unknown, dynamic, or potentially mutated options objects. Supports conditional option objects (`exact ? { ... } : { ... }`) when both branches are plain number options.",
    "Skips prefix-sign diagnostics when `signDisplay: \"never\"` (or a dynamic `signDisplay`) is set or the value is locally proven non-negative (`Math.abs`, `Math.max`/`Math.min`, non-negative literals, `.length`, `-x` under an `x < 0` guard, or an enclosing non-negative guard on the same binding). Skips missing-decimal diagnostics when fraction/significant digits or `notation: \"compact\"` (or a dynamic `notation`) are set, or when the value is locally proven an integer (`Math.round`/`floor`/`ceil`/`trunc`, `parseInt`, `BigInt`, `bigint` bindings, bitwise operations, or integer literals).",
    "Does not follow formatters imported from other modules, does not inspect arbitrary non-currency helper calls, and skips scaled amounts, exchange rates, tests, stories, scripts, generated files, modules importing `node:` packages and non-frontend packages.",
  ],
  examples: [
    {
      id: "prefix-to-locale-string",
      title: "A currency prefix beside toLocaleString traps a minus sign and drops trailing zeros",
      outcome: "match",
      files: [{
        path: "src/balance.tsx",
        source: 'export function Balance({ amount }: { amount: number }) {\n  return <p>{`SAR ${amount.toLocaleString("en-US")}`}</p>;\n}\n',
      }],
      focusPath: "src/balance.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "currency-number-format",
      title: "Intl.NumberFormat with style currency places the sign and fraction digits",
      outcome: "no-match",
      files: [{
        path: "src/balance.tsx",
        source: 'const SAR = new Intl.NumberFormat("en-US", {\n  style: "currency",\n  currency: "SAR",\n  minimumFractionDigits: 2,\n  maximumFractionDigits: 2,\n});\n\nexport function Balance({ amount }: { amount: number }) {\n  return <p>{SAR.format(amount)}</p>;\n}\n',
      }],
      focusPath: "src/balance.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "suffix-missing-decimals",
      title: "A suffix currency without fraction digits prints one or three decimal places",
      outcome: "match",
      files: [{
        path: "src/price.tsx",
        source: 'export function Price({ amount }: { amount: number }) {\n  return <p>{`${amount.toLocaleString("en-US")} ريال`}</p>;\n}\n',
      }],
      focusPath: "src/price.tsx",
      expectedCount: 1,
      public: true,
      scenarioId: "suffix-decimals",
    },
    {
      id: "suffix-explicit-decimals",
      title: "Explicit fraction digits keep trailing zeros consistent",
      outcome: "no-match",
      files: [{
        path: "src/price.tsx",
        source: 'export function Price({ amount }: { amount: number }) {\n  return <p>{`${amount.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ريال`}</p>;\n}\n',
      }],
      focusPath: "src/price.tsx",
      expectedCount: 0,
      public: true,
      scenarioId: "suffix-decimals",
    },
    {
      id: "const-binding-prefix-sign",
      title: "A local formatted binding placed after a currency prefix still traps a minus sign",
      outcome: "match",
      files: [{
        path: "src/card-figure.tsx",
        source: 'export function formatAmount(value: number, currency: string) {\n  const figure = value.toLocaleString("en-US", {\n    minimumFractionDigits: 2,\n    maximumFractionDigits: 2,\n  });\n  return `${currency} ${figure}`;\n}\n',
      }],
      focusPath: "src/card-figure.tsx",
      expectedCount: 1,
      public: true,
      scenarioId: "const-binding",
    },
    {
      id: "const-binding-split-sign",
      title: "Splitting the sign before the currency keeps negative values readable",
      outcome: "no-match",
      files: [{
        path: "src/card-figure.tsx",
        source: 'export function formatAmount(value: number, currency: string) {\n  const sign = value < 0 ? "-" : "";\n  const figure = Math.abs(value).toLocaleString("en-US", {\n    minimumFractionDigits: 2,\n    maximumFractionDigits: 2,\n  });\n  return `${sign}${currency} ${figure}`;\n}\n',
      }],
      focusPath: "src/card-figure.tsx",
      expectedCount: 0,
      public: true,
      scenarioId: "const-binding",
    },
  ],
} as const satisfies RuleDocumentation;
