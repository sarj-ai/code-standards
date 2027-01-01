/** @fileoverview prefer-readonly-record-constant — Document when a module Record constant can be readonly. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_READONLY_RECORD_CONSTANT_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Type a read-only module Record constant as Readonly<Record<…>>.",
  rationale: "A `Record<K, V>` annotation on a module lookup table lets any importer or helper overwrite or delete entries, and `prefer-immutable-module-constant` cannot see through it. `Readonly<Record<K, V>>` keeps the exhaustive key check and lets the compiler reject a later write.",
  remediation: "Wrap the annotation in `Readonly<…>`. Build a new table instead of writing into the constant.",
  category: "correctness",
  autofix: "safe",
  limitations: [
    "Checks module-level `const` bindings annotated with the global `Record<K, V>` or `Partial<Record<K, V>>`. Other annotations stay with `prefer-immutable-module-constant`.",
    "A binding written in the file directly, through `Object.assign`, through a conditional or through a local alias is skipped; passing it to another function counts as a read. Exported constants are reported without a fix because importers may write to them; the compiler then shows those writes. A table whose type is reused through `typeof` also gets no fix, because the other binding may be written.",
    "A private binding not named in UPPER_CASE is reported only when every use reads an entry or its keys' type; passing or returning it may hand a cache to code that fills it.",
    "Readonly is shallow: values stay writable. Generated, test and JavaScript files are skipped.",
  ],
  examples: [
    {
      id: "read-only-label-table",
      title: "Type a private label table readonly",
      outcome: "match",
      files: [{ path: "src/labels.ts", source: "type Kind = \"call\" | \"chat\";\nconst KIND_LABELS: Record<Kind, string> = { call: \"Call\", chat: \"Chat\" };\nexport function label(kind: Kind): string {\n  return KIND_LABELS[kind];\n}\n" }],
      fixedFiles: [{ path: "src/labels.ts", source: "type Kind = \"call\" | \"chat\";\nconst KIND_LABELS: Readonly<Record<Kind, string>> = { call: \"Call\", chat: \"Chat\" };\nexport function label(kind: Kind): string {\n  return KIND_LABELS[kind];\n}\n" }],
      focusPath: "src/labels.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "written-counter-table",
      title: "Keep a table the module writes to",
      outcome: "no-match",
      files: [{ path: "src/counts.ts", source: "const COUNTS: Record<string, number> = {};\nexport function bump(key: string): void {\n  COUNTS[key] = (COUNTS[key] ?? 0) + 1;\n}\n" }],
      focusPath: "src/counts.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
