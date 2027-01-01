/** @fileoverview no-duplicate-type-declaration — the documentation and executable examples of `@sarj/no-duplicate-type-declaration`. */

import type { RuleDocumentation } from "../documentation.js";

const SHARED = "export type SlotKind = 'text' | 'number';\nexport interface Slot {\n  id: string;\n  kind: SlotKind;\n}\n";

export const NO_DUPLICATE_TYPE_DECLARATION_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Declare each named type shape once and import it, instead of copying it into another module.",
  rationale:
    "A module that re-declares another module's interface, object type, literal union or Zod schema under the same name keeps two definitions of one shape. Only one of them is edited when the domain changes, and the copies drift apart without a type error.",
  remediation: "Import the existing declaration (export it from its module if needed), or move the shape to a module both files already depend on.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Compares module-level interfaces, object type aliases, string or number literal unions and const Zod schemas built with object, strictObject, looseObject, discriminatedUnion, union, enum or tuple, each with at least two members, and const Zod schemas with a string-literal brand, against declarations in other non-test, non-generated TypeScript files under the Oxlint working directory.",
    "Compares two packages only when one can import the other: both belong to one workspace (`workspaces` in package.json or pnpm-workspace.yaml in a shared parent folder), or one lists the other as a dependency. Copies in separate applications of one repository are not reported, and neither are copies in packages joined only by a relative import, a tsconfig `paths` entry, or a nested package.json without a workspace.",
    "Two declarations match when the name and the declaration text agree after removing comments and whitespace and unifying quote and separator style. Same-shape declarations with different names, and equivalent shapes written differently, are not reported.",
    "When exactly one copy is exported, only the unexported copies are reported. The index is built once per process.",
  ],
  examples: [
    {
      id: "imported-shape",
      title: "Import the declared shape",
      outcome: "no-match",
      files: [
        { path: "src/editor/slot-config.ts", source: "import type { Slot } from '../models/slots';\nexport const first = (slots: readonly Slot[]) => slots[0];\n" },
        { path: "src/models/slots.ts", source: SHARED },
      ],
      focusPath: "src/editor/slot-config.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "copied-shape",
      title: "Do not copy the shape into another module",
      outcome: "match",
      files: [
        { path: "src/editor/slot-config.ts", source: "import type { SlotKind } from '../models/slots';\ninterface Slot {\n  id: string;\n  kind: SlotKind;\n}\nexport const first = (slots: readonly Slot[]) => slots[0];\n" },
        { path: "src/models/slots.ts", source: SHARED },
      ],
      focusPath: "src/editor/slot-config.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
