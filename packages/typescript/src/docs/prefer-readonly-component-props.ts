/** @fileoverview prefer-readonly-component-props — the documentation and executable examples of `@sarj/prefer-readonly-component-props`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_READONLY_COMPONENT_PROPS_DOCUMENTATION = {
  defaultLevel: "warning",
  requiresTypeInformation: false,
  autofix: "safe",
  summary: "Require readonly properties on exported React component prop contracts.",
  rationale:
    "React props are immutable inputs; declaring prop properties as mutable allows accidental prop mutation and weakens component contracts.",
  remediation: "Add the `readonly` modifier to each component prop property or wrap the props type in `Readonly<...>`.",
  category: "maintainability",
  limitations: [
    "Checks exported `*Props` interfaces and type literals, as well as inline or same-file prop types referenced by PascalCase JSX-returning components. Cross-file imported prop definitions are checked in the module that exports them.",
    "Test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "rejects-mutable-component-props",
      title: "Do not declare mutable properties on exported component Props",
      outcome: "match",
      files: [
        {
          path: "src/button.tsx",
          source: "export interface ButtonProps {\n  label: string;\n}\n",
        },
      ],
      fixedFiles: [
        {
          path: "src/button.tsx",
          source: "export interface ButtonProps {\n  readonly label: string;\n}\n",
        },
      ],
      focusPath: "src/button.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-readonly-component-props",
      title: "Declare component prop properties as readonly",
      outcome: "no-match",
      files: [
        {
          path: "src/button.tsx",
          source: "export interface ButtonProps {\n  readonly label: string;\n}\n",
        },
      ],
      focusPath: "src/button.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
