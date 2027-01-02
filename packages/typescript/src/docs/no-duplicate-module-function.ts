/** @fileoverview no-duplicate-module-function — the documentation and executable examples of `@sarj/no-duplicate-module-function`. */

import type { RuleDocumentation } from "../documentation.js";
import { SHOP_MANIFEST } from "./_shop-manifest.js";

const FORMAT_PRICE = "function formatPrice(cents: number, currency: string) {\n  const amount = (cents / 100).toFixed(2);\n  return `${amount} ${currency.toUpperCase()}`;\n}\n";

export const NO_DUPLICATE_MODULE_FUNCTION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Write each module-level function once per package and import it, instead of copying it into another module.",
  rationale:
    "When two modules of a package carry the same function, a fix reaches only the copy someone was looking at. The other keeps the old behavior and nothing reports the difference.",
  remediation: "Keep one copy, in a module both files can import, and import it in the other. When the copies take different types, give the shared function a parameter type with only the fields it reads.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Compares module-level function declarations and const arrow or function expressions, components and hooks included, with other TypeScript files under the same nearest package.json. Copies in different packages, and files without a package.json above them, are not reported.",
    "Two functions match when they have the same name and their syntax agrees apart from types, formatting, the names of parameters and local variables, and whether the function is a declaration or an arrow. Every module-level name they use must be the same import, the same global, an equal function or an equal constant. A copy under another name is not reported.",
    "A constant is equal only when it is a literal, a flat collection of literals that its module neither exports without `as const`, changes nor passes on, an `Intl` object or a Zod schema. Functions that use any other module value, such as a store, a listener set, a class or a React context, are skipped, because each module has its own.",
    "Functions with fewer than 16 syntax nodes in the body, types not counted, are skipped. So are overloaded functions, functions that use `this`, `arguments`, `import.meta` or a relative `import()`, functions that Next.js or Astro calls by name, tests, stories and generated files. State kept as a property of the function itself is not seen.",
    "When exactly one copy is exported, only the others are reported. A copy is found only when its declaration starts a line. An import through a re-exporting module counts as a different import. The index is built once per process.",
  ],
  examples: [
    {
      id: "imported-function",
      title: "Import the function",
      outcome: "no-match",
      files: [
        { path: "package.json", source: SHOP_MANIFEST },
        { path: "src/cart/total.ts", source: "import { formatPrice } from '../format-price';\nexport const total = (cents: number) => formatPrice(cents, 'sar');\n" },
        { path: "src/format-price.ts", source: `export ${FORMAT_PRICE}` },
      ],
      focusPath: "src/cart/total.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "copied-function",
      title: "Do not copy the function into another module",
      outcome: "match",
      files: [
        { path: "package.json", source: SHOP_MANIFEST },
        { path: "src/cart/total.ts", source: `${FORMAT_PRICE}export const total = (cents: number) => formatPrice(cents, 'sar');\n` },
        { path: "src/format-price.ts", source: `export ${FORMAT_PRICE}` },
      ],
      focusPath: "src/cart/total.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "different-constant",
      title: "Functions that read different constants are not copies",
      outcome: "no-match",
      files: [
        { path: "package.json", source: SHOP_MANIFEST },
        { path: "src/invoices.ts", source: "const PREFIX = 'INV';\nexport const toReference = (id: number) => `${PREFIX}-${String(id).padStart(6, '0')}`.toUpperCase();\n" },
        { path: "src/refunds.ts", source: "const PREFIX = 'REF';\nexport const toReference = (id: number) => `${PREFIX}-${String(id).padStart(6, '0')}`.toUpperCase();\n" },
      ],
      focusPath: "src/invoices.ts",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
