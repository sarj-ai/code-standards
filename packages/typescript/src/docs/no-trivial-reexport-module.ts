/** @fileoverview no-trivial-reexport-module — the documentation and executable examples of `@sarj/no-trivial-reexport-module`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_TRIVIAL_REEXPORT_MODULE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Avoid app modules that only re-export from a single sibling file.",
  rationale: "A non-entrypoint module whose sole purpose is re-exporting symbols from one sibling file creates redundant indirection, extra module graph edges, and confusion about the canonical import path.",
  remediation: "Import directly from the defining sibling module and remove the pass-through re-export file.",
  category: "architecture",
  limitations: [
    "Reports non-entrypoint modules whose top-level statements consist exclusively of `export ... from './...'` statements targeting a single relative sibling specifier.",
    "Exempts package entrypoints (`src/index.*`), multi-source barrel files, external/parent re-exports, tests, stories, and generated files.",
  ],
  examples: [
    {
      id: "defines-or-combines",
      title: "Define exports directly instead of aliasing a single sibling",
      outcome: "no-match",
      files: [{ path: "src/components/button.ts", source: "export function Button() {\n  return 'button';\n}\n" }],
      focusPath: "src/components/button.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "single-sibling-reexport",
      title: "Do not re-export solely from one sibling file",
      outcome: "match",
      files: [{ path: "src/components/button-alias.ts", source: "export { Button } from './button';\n" }],
      focusPath: "src/components/button-alias.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
