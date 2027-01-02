/** @fileoverview prefer-intl-list-format — the documentation and executable examples of `@sarj/prefer-intl-list-format`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_INTL_LIST_FORMAT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use `Intl.ListFormat` instead of hand-joining English lists with `slice(0, -1).join(\", \")`.",
  rationale:
    "Slicing off the last element, joining the head with `\", \"`, and appending `\" and \"` or `\" or \"` with the final item forces manual length guards (`if (items.length <= 1)`), `?? \"\"` fallbacks for unchecked indexing, and risks stray two-item Oxford commas (`\"a, and b\"`). `Intl.ListFormat` handles zero, one, two, and three or more items in one standard call across Node, browsers, and edge runtimes.",
  remediation:
    "Replace the manual slice-and-join with `new Intl.ListFormat(\"en-GB\", { style: \"long\", type: \"conjunction\" }).format(items)` (or `\"en-US\"` when an Oxford comma is intended, and `type: \"disjunction\"` for `\" or \"`). Use `\"en-GB\"` to omit the Oxford comma (`\"a, b and c\"`) and `\"en\"` or `\"en-US\"` to include it on three or more items (`\"a, b, and c\"`). Hoist the formatter to a module-level `const` in hot paths so it is constructed once. Because `Intl.ListFormat.prototype.format` throws a `TypeError` on non-string elements, convert numeric arrays with `.map(String)`, typed arrays with `Array.from(bytes, String)`, and clean nullable or sparse lists with `.filter((x) => x != null)` or `.map((x) => x ?? \"\")` rather than `.map(String)` (which turns `null`/`undefined` into literal text). Keep surrounding singular/plural guards whenever the prose around the list changes (for example, `\"Row ... has\"` vs `\"Rows ... have\"`).",
  category: "maintainability",
  requiresTypeInformation: false,
  limitations: [
    "Reports template literals, `+` concatenations, and file-local join helpers combining `items.slice(0, -1).join(\", \")`, `items.slice(0, items.length - 1).join(\", \")`, or `items.toSpliced(-1).join(\", \")` with `\" and \"`, `\", and \"`, `\" or \"`, or `\", or \"` and the last element (`items.at(-1)`, `items[items.length - 1]`, `items.slice(-1).join(\"\")`, `items.slice(-1)[0]`, or `items.slice(-1).at(0)`), including never-reassigned local bindings and matching property projections such as `head.map((p) => p.en).join(\", \")` with `last.en`.",
    "Silent on non-English or dynamic separators and conjunctions (such as Arabic `\"، \"` or translation lookups), non-list joins (`\" \"`, `\"\\n\"`, `\"\"`, `\"/\"`), mismatched or shadowed source arrays, locally shadowed `Intl`, class or object-literal getters on `this.<prop>`, and lists where the tail is transformed differently from the head.",
    "Silent when the source array, `this.<prop>`, or intermediate binding is mutated, reassigned, aliased, passed to a call, or exposed to an ancestor method call or nested closure mutation between initialization and use, and silent in test and generated files.",
    "The rule has no type information, so untyped non-iterable custom classes that expose `.slice`, `.join`, and `.at`, as well as inherited class getters defined on a superclass, are not distinguished.",
    "Provides no autofix because `Intl.ListFormat.prototype.format()` throws on non-string items and removing surrounding length guards or changing two-item comma behavior requires the caller's intent.",
  ],
  examples: [
    {
      id: "hand-joined-conjunction",
      title: "Format an English conjunction list",
      outcome: "match",
      scenarioId: "conjunction",
      files: [{ path: "src/format.ts", source: 'export function joinNames(names: readonly string[]): string {\n  if (names.length <= 1) return names[0] ?? "";\n  return `${names.slice(0, -1).join(", ")} and ${names.at(-1) ?? ""}`;\n}\n' }],
      focusPath: "src/format.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "intl-list-format-conjunction",
      title: "Format an English conjunction list",
      outcome: "no-match",
      scenarioId: "conjunction",
      files: [{ path: "src/format.ts", source: 'const LIST_EN = new Intl.ListFormat("en-GB", { style: "long", type: "conjunction" });\n\nexport function joinNames(names: readonly string[]): string {\n  return LIST_EN.format(names);\n}\n' }],
      focusPath: "src/format.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "hand-joined-oxford-disjunction",
      title: "Format an Oxford disjunction list",
      outcome: "match",
      scenarioId: "disjunction",
      files: [{ path: "src/choices.ts", source: 'export function describeChoices(options: readonly string[]): string {\n  const head = options.slice(0, -1).join(", ");\n  const last = options.at(-1) ?? "";\n  return `${head}, or ${last}`;\n}\n' }],
      focusPath: "src/choices.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "intl-list-format-oxford-disjunction",
      title: "Format an Oxford disjunction list",
      outcome: "no-match",
      scenarioId: "disjunction",
      files: [{ path: "src/choices.ts", source: 'const CHOICES_EN = new Intl.ListFormat("en-US", { style: "long", type: "disjunction" });\n\nexport function describeChoices(options: readonly string[]): string {\n  return CHOICES_EN.format(options);\n}\n' }],
      focusPath: "src/choices.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
