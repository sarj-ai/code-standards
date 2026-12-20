/** @fileoverview require-typed-mock-fn — documentation and executable examples for typed Vitest mocks. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_TYPED_MOCK_FN_DOCUMENTATION = {
  summary: "Give stored or configured Vitest mocks an explicit function contract.",
  rationale: "An unconstrained mock accepts stale arguments and can return values its real collaborator would never supply. Capturing the function signature keeps the mock and implementation in sync.",
  remediation: "Pass the real function type as the generic argument to vi.fn, or use an implementation with a checked signature.",
  category: "testing",
  defaultLevel: "warning",
  autofix: "suggestion",
  limitations: ["Checks bare Vitest fn() calls without an implementation in untyped variable declarations, direct mock-configuration chains, and module or hoisted factory object properties. Inline callback arguments and implementations that infer a signature are accepted. Suggests the replaced member's type when the mock is a property of a top-level vi.mock factory object, directly or through a binding or returned object. In TypeScript files, also suggests the parameter or React prop type for a stable local mock that flows into a unique visible collaborator contract; tsc decides whether the suggestion fits."],
  examples: [
    { id: "untyped-save-result", title: "Configuration can bypass the real return contract", outcome: "match", files: [{ path: "store.test.ts", source: "import { vi } from 'vitest'; const save = vi.fn().mockResolvedValue({ ok: 1 });" }], focusPath: "store.test.ts", expectedCount: 1, public: true },
    { id: "typed-save-result", title: "Use the collaborator's signature", outcome: "no-match", files: [{ path: "store.test.ts", source: "import { vi } from 'vitest'; interface Store { save(id: string): Promise<{ ok: boolean }> } const save = vi.fn<Store['save']>().mockResolvedValue({ ok: true });" }], focusPath: "store.test.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
