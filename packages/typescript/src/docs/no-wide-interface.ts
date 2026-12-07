/** @fileoverview no-wide-interface — Split contracts that declare more than twelve operations. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_WIDE_INTERFACE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Split contracts that declare more than twelve operations.",
  rationale: "Implementations and fakes must supply the full contract. Focused role interfaces let consumers request the capabilities they use.",
  remediation: "Group operations by role into smaller interfaces and let one implementation satisfy those interfaces.",
  category: "architecture",
  autofix: "none",
  limitations: [
    "Counts public abstract instance methods and directly declared interface methods or function-typed properties. Inherited methods and concrete helpers are excluded.",
    "Counts overloads once. A corresponding singleton and Many method count as one operation, as do get and getByIds when getMany is absent.",
    "Exempts interfaces whose declared members are all property signatures typed as string or as functions that explicitly return string.",
  ],
  examples: [
    {
      id: "review-change",
      title: "The operations contract has thirteen methods",
      outcome: "match",
      files: [{ path: "service.ts", source: "interface Connector {read(): void; update(): void; create(): void; destroy(): void; watch(): void; detach(): void; enable(): void; disable(): void; connect(): void; disconnect(): void; resolve(): void; register(): void; flush(): void;}" }],
      focusPath: "service.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "explicit-contract",
      title: "Twelve operations fit within the interface limit",
      outcome: "no-match",
      files: [{ path: "service.ts", source: "interface Connector {read(): void; update(): void; create(): void; destroy(): void; watch(): void; detach(): void; enable(): void; disable(): void; connect(): void; disconnect(): void; resolve(): void; register(): void;}" }],
      focusPath: "service.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
