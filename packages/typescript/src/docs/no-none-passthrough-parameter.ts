/** @fileoverview no-none-passthrough-parameter — documentation and executable examples for `@sarj/no-none-passthrough-parameter`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_NONE_PASSTHROUGH_PARAMETER_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Require a non-nullish parameter instead of accepting null or undefined only to return early.",
  rationale:
    "Accepting `T | null | undefined` only to return `null`, `undefined`, or `void` on the first line pushes absence handling into every callee and widens return types across call chains instead of branching once at the caller.",
  remediation:
    "Type the parameter as non-nullish `T`, remove the leading early return, and check for absence at the call site before invoking the helper.",
  category: "maintainability",
  limitations: [
    "Reports functions and methods whose first statement is an `if` without `else` returning `void`, `null`, or `undefined`, or whose body is a single `parameter && value` expression or a single conditional (ternary) expression returning `null` or `undefined`, when the guard covers all nullish types declared on the parameter and the remaining body or branch uses the parameter strictly as non-nullish.",
    "Skips absence-to-default mappings (including `\"\"`), React components (JSX bodies or PascalCase `.tsx`/`.jsx` functions), React hooks (`use*`), inline callbacks, functions passed as callback references (local or exported), `override`, inherited, and interface-implemented methods, and self-recursive functions and methods.",
    "Test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "passthrough-nullable-parameter",
      title: "Helper accepts undefined only to return null immediately",
      outcome: "match",
      files: [
        {
          path: "src/format.ts",
          source:
            "export function normalizeLabel(value: string | undefined): string | null {\n" +
            "  if (!value) return null;\n" +
            "  return value.trim().toLowerCase();\n" +
            "}\n",
        },
      ],
      focusPath: "src/format.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "passthrough-ternary-parameter",
      title: "Arrow helper accepts null only to return null in a ternary",
      outcome: "match",
      files: [
        {
          path: "src/notice.ts",
          source:
            "type Status = \"open\" | \"closed\";\n" +
            "const LABELS: Record<Status, string> = { open: \"Open\", closed: \"Closed\" };\n" +
            "export const statusLabel = (status: Status | null): string | null =>\n" +
            "  status === null ? null : LABELS[status];\n",
        },
      ],
      focusPath: "src/notice.ts",
      expectedCount: 1,
      public: false,
    },
    {
      id: "required-parameter",
      title: "Helper requires a non-nullish value and callers branch on absence",
      outcome: "no-match",
      files: [
        {
          path: "src/format.ts",
          source:
            "export function normalizeLabel(value: string): string {\n" +
            "  return value.trim().toLowerCase();\n" +
            "}\n",
        },
      ],
      focusPath: "src/format.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
