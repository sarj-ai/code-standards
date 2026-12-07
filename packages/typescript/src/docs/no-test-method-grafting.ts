/** @fileoverview no-test-method-grafting — documentation and executable examples for test collaborator replacement. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_TEST_METHOD_GRAFTING_DOCUMENTATION = {
  summary: "Inject a typed fake or configure the existing mock instead of replacing a test collaborator method.",
  rationale: "Assigning a new implementation can hide a change in the collaborator contract and discards the original mock's call history.",
  remediation: "Configure the existing typed mock, or pass a typed fake through the collaborator's dependency port.",
  category: "testing",
  defaultLevel: "warning",
  limitations: ["Checks direct replacements of local class methods, object-literal shorthand methods, and existing Vitest mock properties. Arbitrary imported instances, receiver values returned by a factory, and ordinary callable-valued fixture fields are excluded."],
  examples: [
    { id: "replace-typed-mock", title: "Keep the original mock signature and observations", outcome: "match", files: [{ path: "store.test.ts", source: "import { vi } from 'vitest'; const store = { save: vi.fn<Store['save']>() }; store.save = vi.fn();" }], focusPath: "store.test.ts", expectedCount: 1, public: true },
    { id: "configure-typed-mock", title: "Configure the existing typed mock", outcome: "no-match", files: [{ path: "store.test.ts", source: "import { vi } from 'vitest'; const store = { save: vi.fn<Store['save']>() }; store.save.mockResolvedValue(saved);" }], focusPath: "store.test.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
