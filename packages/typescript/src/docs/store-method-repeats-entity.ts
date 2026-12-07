/** @fileoverview store-method-repeats-entity — Keep store method names focused on their action and qualifier. */

import type { RuleDocumentation } from "../documentation.js";

export const STORE_METHOD_REPEATS_ENTITY_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Keep store method names focused on their action and qualifier.",
  rationale: "A store name already identifies its entity. Repeating the entity makes common actions less consistent across storage interfaces.",
  remediation: "Keep the verb and any qualifier in the method name. Update the corresponding interface, implementation and callers together.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Checks public methods on owned interfaces and classes named for a Store or Repository. Reports an action followed immediately by all or a trailing part of the entity, with optional ordinary plural spelling and a prepositional qualifier.",
    "State verbs, different entity nouns and names whose shortening would collide with another method are excluded.",
  ],
  examples: [
    {
      id: "review-change",
      title: "The method repeats the entity already named by the store",
      outcome: "match",
      files: [{ path: "service.ts", source: "interface InvoiceLineStore { listLinesForInvoice(id: string): void }" }],
      focusPath: "service.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "explicit-contract",
      title: "The store name identifies the entity",
      outcome: "no-match",
      files: [{ path: "service.ts", source: "interface InvoiceLineStore { listForInvoice(id: string): void }" }],
      focusPath: "service.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
