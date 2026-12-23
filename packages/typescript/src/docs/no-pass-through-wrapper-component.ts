/** @fileoverview no-pass-through-wrapper-component — the documentation and executable examples of `@sarj/no-pass-through-wrapper-component`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_PASS_THROUGH_WRAPPER_COMPONENT_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Avoid pass-through wrapper components that only forward props to a single element.",
  rationale: "A wrapper component that forwards `{...props}` to a single JSX element without adding hooks, state, default props, or styling adds indirection and extra fiber nodes without carrying domain semantics.",
  remediation: "Use the underlying component directly at call sites, or add the domain-specific defaults, behavior, or styling that justify a dedicated component.",
  category: "maintainability",
  limitations: [
    "Reports PascalCase function declarations and arrow/function expressions whose body returns a single JSX element with only a `{...props}` spread (and optional forwarded `{children}`).",
    "Skips generic wrappers with explicit type parameters or JSX type arguments, async/generator functions, native elements wrapped in a shared UI directory (`components/ui`, `design-system`), tests, stories, and generated files.",
  ],
  examples: [
    {
      id: "adds-defaults",
      title: "Add domain defaults or styling in a wrapper",
      outcome: "no-match",
      files: [{ path: "src/user-button.tsx", source: "import { Button, type ButtonProps } from './button';\nexport function UserButton(props: ButtonProps) {\n  return <Button variant=\"secondary\" {...props} />;\n}\n" }],
      focusPath: "src/user-button.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "pure-pass-through",
      title: "Do not wrap a component only to forward all props",
      outcome: "match",
      files: [{ path: "src/user-button.tsx", source: "import { Button, type ButtonProps } from './button';\nexport function UserButton(props: ButtonProps) {\n  return <Button {...props} />;\n}\n" }],
      focusPath: "src/user-button.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
