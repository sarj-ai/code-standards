/** @fileoverview prefer-readonly-record-fields — Document when private record fields can be readonly. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_READONLY_RECORD_FIELDS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Make proven private record field bindings readonly.",
  rationale: "Readonly bindings preserve the fields a private producer sets together and let the compiler catch later reassignment.",
  remediation: "Declare the record's fields readonly and construct a replacement when it needs to change.",
  category: "correctness",
  autofix: "safe",
  limitations: [
    "Checks top-level, module-private plain type aliases and interfaces used only in explicit annotations on local const object literals. The literals must stay within the file and have only property reads or direct one-argument JSON.stringify calls. Reports and fixes individual field modifiers.",
    "Value escapes, writes, accessors, methods, custom serialization, type queries, exported or merged types, custom prototypes, computed keys and unproven spreads are excluded. Generated and test code are skipped. Readonly fields are shallow.",
  ],
  examples: [
    {
      id: "private-span-fields",
      title: "Make a private geometry record readonly",
      outcome: "match",
      files: [{ path: "src/span.ts", source: "export {}; type Span = { start: number; end: number }; const span: Span = { start: 0, end: 1 }; const width = span.end - span.start;" }],
      fixedFiles: [{ path: "src/span.ts", source: "export {}; type Span = { readonly start: number; readonly end: number }; const span: Span = { start: 0, end: 1 }; const width = span.end - span.start;" }],
      focusPath: "src/span.ts",
      expectedCount: 2,
      public: true,
    },
    {
      id: "explicit-readonly-span",
      title: "Preserve the fields selected at construction",
      outcome: "no-match",
      files: [{ path: "src/span.ts", source: "export {}; type Span = { readonly start: number; readonly end: number }; const span: Span = { start: 0, end: 1 }; const width = span.end - span.start;" }],
      focusPath: "src/span.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
