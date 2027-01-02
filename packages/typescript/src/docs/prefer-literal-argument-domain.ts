/** @fileoverview prefer-literal-argument-domain — the documentation and executable examples of `@sarj/prefer-literal-argument-domain`. */

import type { RuleDocumentation } from "../documentation.js";

const CALLS = "export const create = (id: string) => audit('create', id);\nexport const remove = (id: string) => audit('delete', id);\n";
const BODY = " {\n  rows.push({ action, id });\n}\n";
const ROWS = "const rows: { action: string; id: string }[] = [];\n";

export const PREFER_LITERAL_ARGUMENT_DOMAIN_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Type an input of a private function as the few words its calls pass, not as `string`.",
  rationale:
    "When every call passes `'create'` or `'delete'`, the input is a choice, but `string` hides that. A misspelled word compiles and is stored, counted or compared as a new value, and a reader has to search for the calls to learn which words exist.",
  remediation: "Replace `string` with a union of the words, such as `'create' | 'delete'`, or with the type that already lists them.",
  category: "maintainability",
  autofix: "suggestion",
  limitations: [
    "Checks inputs typed `string`, or `string` and null or undefined, of functions and `#methods` that are only called directly in their own file. That covers parameters, the fields of an options object and the props of a component, when their type is written in place or used only there.",
    "The name must end in a word for a choice, such as `action`, `kind`, `method`, `reason`, `status` or `type`. Names for open text, such as `key`, `id`, `name`, `label` or `path`, are not checked. An input named `code` or `error` is reported only when one of the words has an underscore, such as `not_found`.",
    "Every use must pass a fixed word: a literal, a condition between literals or an unannotated constant that holds one. A word is two or more letters or digits without spaces that start with a small letter, or an HTTP method. There must be at least two different words.",
    "Skips parameters that are only put into a template string, because they are a piece of a name, and parameters that the function changes. Tests and generated files are skipped.",
    "The suggestion doesn't check the body of the function. Code there that compares the input with a word that no call passes stops compiling.",
  ],
  examples: [
    { id: "union", title: "Name the words", outcome: "no-match", files: [{ path: "src/audit.ts", source: `${ROWS}function audit(action: 'create' | 'delete', id: string)${BODY}${CALLS}` }], focusPath: "src/audit.ts", expectedCount: 0, public: true },
    { id: "string", title: "Do not hide them behind string", outcome: "match", files: [{ path: "src/audit.ts", source: `${ROWS}function audit(action: string, id: string)${BODY}${CALLS}` }], focusPath: "src/audit.ts", expectedCount: 1, public: true },
  ],
} as const satisfies RuleDocumentation;
