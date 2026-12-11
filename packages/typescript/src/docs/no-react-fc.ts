/** @fileoverview no-react-fc — the documentation and executable examples of `@sarj/no-react-fc`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_REACT_FC_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Disallow legacy React.FC and React.FunctionComponent type annotations on components.",
  rationale:
    "`React.FC` and `React.FunctionComponent` are verbose React 17/18 idioms that break generic function components, obscure return types, and add no safety over typing the props parameter directly.",
  remediation:
    "Remove the `React.FC` or `React.FunctionComponent` annotation and type the props parameter directly on a function declaration or arrow function.",
  category: "maintainability",
  requiresTypeInformation: false,
  limitations: [
    "Flags `FC` and `FunctionComponent` imported from `react` (including aliased type imports) as well as `React.FC` and `React.FunctionComponent` via a `react` import or the global `React` namespace.",
    "Declaration files (`.d.ts`) and locally declared non-React `FC` types are ignored.",
  ],
  examples: [
    {
      id: "typed-props-component",
      title: "Type component props directly",
      outcome: "no-match",
      files: [{
        path: "src/greeting.tsx",
        source: "interface GreetingProps { name: string }\n\nexport function Greeting({ name }: GreetingProps) {\n  return <p>Hello, {name}</p>;\n}\n",
      }],
      focusPath: "src/greeting.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "legacy-react-fc",
      title: "Component annotated with React.FC",
      outcome: "match",
      files: [{
        path: "src/greeting.tsx",
        source: "import type React from \"react\";\n\ninterface GreetingProps { name: string }\n\nexport const Greeting: React.FC<GreetingProps> = ({ name }) => <p>Hello, {name}</p>;\n",
      }],
      focusPath: "src/greeting.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
