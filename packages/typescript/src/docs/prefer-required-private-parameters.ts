/** @fileoverview prefer-required-private-parameters — the documentation and executable examples of `@sarj/prefer-required-private-parameters`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_REQUIRED_PRIVATE_PARAMETERS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Require the inputs of a private function that every call already passes.",
  rationale:
    "A default or a `?` tells the reader that some caller leaves the input out. When none does, they look for a case that doesn't exist, and a new caller that forgets the input still compiles.",
  remediation:
    "When every use passes a value, remove the default and any `?` or undefined in the type. Give the parameter a type if the default supplied it. When no use passes the input, remove it and the code it guards.",
  category: "maintainability",
  requiresTypeInformation: true,
  limitations: [
    "Reads parameters of functions, and props of components, that one TypeScript module declares and never exports. Every use must be a direct call or a JSX element in that module. An export, a use as a value, a spread or an annotated variable keeps the function silent.",
    "Props are read from a type literal in the signature or from a private type that nothing else uses. Fields of other option objects aren't checked, and neither are children, key and ref. A prop that no element passes isn't reported, because a parent can inject it.",
    "A passed value counts only when its type excludes undefined, so any, unknown and type parameters stay silent. The project needs strictNullChecks. Without noUncheckedIndexedAccess, only literals, functions, elements and new objects count.",
    "Skips names that say who is acting or how long to wait, inputs the body reassigns or deletes under their own name, functions that read arguments, and a parameter behind an optional one that has to stay optional.",
    "A type assertion on an earlier variable is believed. A variable or a useState call that takes its type from the input may need its own type once the input is required; the compiler reports that.",
  ],
  examples: [
    {
      id: "default-no-call-uses",
      scenarioId: "unused-default",
      title: "Drop a default that never applies",
      outcome: "match",
      files: [{ path: "greeting.ts", source: 'function greet(name: string, mark = "!") {\n  return name + mark;\n}\nexport const greetings = [greet("Mona", "."), greet("Sara", "?")];\n' }],
      focusPath: "greeting.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "required-input",
      scenarioId: "unused-default",
      title: "Require the input every call passes",
      outcome: "no-match",
      files: [{ path: "greeting.ts", source: 'function greet(name: string, mark: string) {\n  return name + mark;\n}\nexport const greetings = [greet("Mona", "."), greet("Sara", "?")];\n' }],
      focusPath: "greeting.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "optional-prop-every-element-passes",
      scenarioId: "optional-prop",
      title: "Require a prop that every element passes",
      outcome: "match",
      files: [{ path: "badge.tsx", source: 'function Badge({ label }: { readonly label?: string }) {\n  return <span>{label}</span>;\n}\nexport const badges = () => [<Badge label="New" />, <Badge label="Paid" />];\n' }],
      focusPath: "badge.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "required-prop",
      scenarioId: "optional-prop",
      title: "Say that the prop is required",
      outcome: "no-match",
      files: [{ path: "badge.tsx", source: 'function Badge({ label }: { readonly label: string }) {\n  return <span>{label}</span>;\n}\nexport const badges = () => [<Badge label="New" />, <Badge label="Paid" />];\n' }],
      focusPath: "badge.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
