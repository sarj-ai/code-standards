/** @fileoverview no-open-record-fixed-key-read — Document the fixed-field contract check. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_OPEN_RECORD_FIXED_KEY_READ_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Declare named contracts for fixed fields read from open records.",
  rationale: "Reading a fixed set of fields through an open map leaves the application shape implicit. A named record makes the contract available to the compiler and a schema can validate untrusted fields at the boundary.",
  remediation: "Use a named TypeScript record for a trusted value. For raw input, declare a focused Zod object schema and read its parsed output. Preserve existing optional fields, defaults and rejection behavior.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Checks two or more distinct literal keys read from the same stable binding within one function. Accepts dot access, string-literal brackets and literal in checks as evidence. Assignment targets and repeated reads of one key are excluded.",
    "Recognizes explicit Record<string, unknown>, Readonly wrappers, string index signatures of unknown, and object. A same-file function with an explicit open-record type predicate can supply evidence in a positive if branch or the right side of &&.",
    "Dynamic keys and Object.keys, Object.values or Object.entries iteration are excluded. Generated files and tests are skipped. Type aliases, nested receivers, imported guards and schema input inference are not resolved.",
  ],
  examples: [
    {
      id: "fixed-record-reads",
      title: "Name the record used to build an application label",
      outcome: "match",
      files: [{ path: "src/contact.ts", source: 'function label(row: Record<string, unknown>) { return String(row["name"]) + String(row["phone"]); }' }],
      focusPath: "src/contact.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "declared-record",
      title: "Read the fields through a declared contact record",
      outcome: "no-match",
      files: [{ path: "src/contact.ts", source: "interface Contact { name: string; phone: string } function label(row: Contact) { return row.name + row.phone; }" }],
      focusPath: "src/contact.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
