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
  autofix: "safe",
  requiresTypeInformation: false,
  limitations: [
    "Flags `FC` and `FunctionComponent` imported from `react` (including aliased type imports) as well as `React.FC` and `React.FunctionComponent` via a `react` import or the global `React` namespace.",
    "Declaration files (`.d.ts`) and locally declared non-React `FC` types are ignored.",
    "Autofix rewrites non-exported `const` components initialized directly to an arrow function or function expression with either zero parameters (when `React.FC` has no type argument or `Record<string, never>`) or one unannotated `Identifier` or `ObjectPattern` parameter, moving the props type onto the parameter and removing a now-unused named `FC`/`FunctionComponent` import.",
    "Autofix abstains on exported components, wrapped initializers (`memo`, `forwardRef`, HOCs, conditionals), rest/default/pre-typed/multiple parameters, components with member access (`.displayName`, `.defaultProps`, `.propTypes`), `typeof` queries, non-JSX value escapes, JSX usages passing children, or comments inside removed annotation or import spans.",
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
        source: "import type { FC } from \"react\";\n\ninterface GreetingProps { name: string }\n\nconst Greeting: FC<GreetingProps> = ({ name }) => <p>Hello, {name}</p>;\n\nexport function Page() {\n  return <Greeting name=\"Ada\" />;\n}\n",
      }],
      fixedFiles: [{
        path: "src/greeting.tsx",
        source: "interface GreetingProps { name: string }\n\nconst Greeting = ({ name }: GreetingProps) => <p>Hello, {name}</p>;\n\nexport function Page() {\n  return <Greeting name=\"Ada\" />;\n}\n",
      }],
      focusPath: "src/greeting.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
