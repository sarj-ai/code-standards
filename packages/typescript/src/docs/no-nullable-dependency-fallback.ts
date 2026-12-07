/** @fileoverview no-nullable-dependency-fallback — Choose a nullable dependency's callable fallback at the composition boundary. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_NULLABLE_DEPENDENCY_FALLBACK_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Choose a nullable dependency's callable fallback at the composition boundary.",
  rationale: "An optional callable dependency with a local implementation fallback hides which behavior the caller selected and leaves construction timing inside the consumer.",
  remediation: "Supply a concrete callable from the composition boundary and make the dependency required. Keep optional inputs whose absence is a supported state.",
  category: "architecture",
  autofix: "none",
  limitations: [
    "Checks nullish-coalescing expressions with an explicitly nullable parameter or optional member of a local options declaration, and a direct call on the chosen value. A same-function const may retain that value. Constructed fallbacks require a declared or imported collaborator.",
    "Constructor defaults, caller-owned data defaults, imported options declarations and interprocedural forwarding are excluded.",
  ],
  examples: [
    {
      id: "review-change",
      title: "The helper chooses between the supplied fetch and a global",
      outcome: "match",
      files: [{ path: "service.ts", source: "function get(options: { fetch?: typeof globalThis.fetch }) { const request = options.fetch ?? globalThis.fetch; return request('/items'); }" }],
      focusPath: "service.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "explicit-contract",
      title: "Supply the fetch implementation at composition time",
      outcome: "no-match",
      files: [{ path: "service.ts", source: "function get(options: { fetch: typeof globalThis.fetch }) { return options.fetch('/items'); }" }],
      focusPath: "service.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
