/** @fileoverview no-duplicate-module-constant — the documentation and executable examples of `@sarj/no-duplicate-module-constant`. */

import type { RuleDocumentation } from "../documentation.js";
import { SHOP_MANIFEST } from "./_shop-manifest.js";

const CLOSED = "const CLOSED_STATUSES = ['approved', 'rejected', 'withdrawn'];\n";
const IS_CLOSED = "export const isClosed = (status: string) => CLOSED_STATUSES.includes(status);\n";

export const NO_DUPLICATE_MODULE_CONSTANT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Declare each list, table or long text once per package and import it, instead of repeating it in another module.",
  rationale:
    "When two modules declare the same list of statuses, they agree only until someone adds a status to one of them. The other keeps the old list and nothing reports the difference.",
  remediation: "Keep one declaration, in a module both files can import, and import it in the other.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Compares module-level `const` declarations whose name is in upper case with other TypeScript files under the same nearest package.json. A copy under another name or in another package is not reported.",
    "The value must be too particular to be written twice by chance: a list, object, `Set` or `Map` with at least three literals, a text or regular expression of at least 16 characters, or a calculation with at least two numbers apart from factors of time and size. A single number, such as a timeout of `30_000` or `30 * 1000`, is never reported.",
    "Two values are equal when they have the same literals in the same order, whatever their types, quotes and formatting. A name inside the value must stand for the same thing in both modules. Values that call a function are skipped, apart from `Object.freeze`. So are patterns with the `g` or `y` flag, which keep a position, and lists whose texts differ only in a number, such as the keys of placeholder rows.",
    "When exactly one copy is exported, only the others are reported. Tests, stories and generated files are skipped. A copy is found only when its declaration starts a line, and the index is built once per process.",
  ],
  examples: [
    {
      id: "imported-constant",
      title: "Import the list",
      outcome: "no-match",
      files: [
        { path: "package.json", source: SHOP_MANIFEST },
        { path: "src/requests/actions.ts", source: `import { CLOSED_STATUSES } from '../statuses';\n${IS_CLOSED}` },
        { path: "src/statuses.ts", source: `export ${CLOSED}` },
      ],
      focusPath: "src/requests/actions.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "repeated-constant",
      title: "Do not repeat the list in another module",
      outcome: "match",
      files: [
        { path: "package.json", source: SHOP_MANIFEST },
        { path: "src/requests/actions.ts", source: `${CLOSED}${IS_CLOSED}` },
        { path: "src/statuses.ts", source: `export ${CLOSED}` },
      ],
      focusPath: "src/requests/actions.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "different-list",
      title: "Lists with the same name and other members are not copies",
      outcome: "no-match",
      files: [
        { path: "package.json", source: SHOP_MANIFEST },
        { path: "src/refunds.ts", source: "const CLOSED_STATUSES = ['paid', 'rejected', 'withdrawn'];\nexport const isClosed = (status: string) => CLOSED_STATUSES.includes(status);\n" },
        { path: "src/statuses.ts", source: `export ${CLOSED}` },
      ],
      focusPath: "src/refunds.ts",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
