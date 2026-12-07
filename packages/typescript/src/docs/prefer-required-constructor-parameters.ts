/** @fileoverview prefer-required-constructor-parameters — Make constructor configuration and dependencies explicit at the call site. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_REQUIRED_CONSTRUCTOR_PARAMETERS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Make constructor configuration and dependencies explicit at the call site.",
  rationale: "Constructor defaults let callers omit composition choices. A required parameter makes the caller choose what to pass, including when absence is part of the domain.",
  remediation: "Pass configuration and dependencies explicitly from the composition boundary. Preserve a nullable type when an absent value is a meaningful choice.",
  category: "architecture",
  autofix: "none",
  limitations: [
    "Checks optional and initialized parameters of concrete constructor implementations in TypeScript source. Overload groups, builtin error subclasses and the native ErrorOptions type are excluded.",
  ],
  examples: [
    {
      id: "review-change",
      title: "A constructor silently selects its default name",
      outcome: "match",
      files: [{ path: "service.ts", source: "class Service { readonly #name: string; constructor(name = 'default') { this.#name = name; } }" }],
      focusPath: "service.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "explicit-contract",
      title: "The caller explicitly supplies its name or absence",
      outcome: "no-match",
      files: [{ path: "service.ts", source: "class Service { constructor(readonly name: string | null) {} }" }],
      focusPath: "service.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
