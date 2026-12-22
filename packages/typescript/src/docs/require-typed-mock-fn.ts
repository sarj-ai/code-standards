/** @fileoverview require-typed-mock-fn — documentation and executable examples for typed Vitest mocks. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_TYPED_MOCK_FN_DOCUMENTATION = {
  summary: "Give stored or configured Vitest mocks an explicit function contract.",
  rationale: "An unconstrained mock accepts stale arguments and can return values its real collaborator would never supply. Capturing the function signature keeps the mock and implementation in sync.",
  remediation: "Pass the real function type as the generic argument to vi.fn, or use an implementation with a checked signature.",
  category: "testing",
  defaultLevel: "warning",
  autofix: "suggestion",
  limitations: ["Checks bare Vitest fn() calls without an implementation in untyped variable declarations, direct mock-configuration chains, and module or hoisted factory object properties. Inline callback arguments and implementations that infer a signature are accepted. Suggests the replaced member's type when the mock is a property of a top-level vi.mock factory object, directly or through a binding, a nested hoisted object, Object.assign, a returned object, or a value configured with mockReturnValue, mockResolvedValue, or mockImplementation. A mock that replaces two different members gets no suggestion. A mock reached through a result or a hoisted object also gets none when another use may hand it to a different collaborator. In TypeScript files, also suggests a parameter or React prop type for stable local mocks with a unique visible collaborator contract. Directly configured JSX props require a visible non-generic local function declaration and tsrs proof of a single non-union declared and contextual callback contract. Without semantic services, these sites still report without a suggestion. Vitest stubGlobal replacements of fetch, supported window methods, and Web Storage methods use the corresponding global member type; tsc decides whether the suggestion fits."],
  examples: [
    { id: "untyped-save-result", title: "Configuration can bypass the real return contract", outcome: "match", files: [{ path: "store.test.ts", source: "import { vi } from 'vitest'; const save = vi.fn().mockResolvedValue({ ok: 1 });" }], focusPath: "store.test.ts", expectedCount: 1, public: true },
    { id: "typed-save-result", title: "Use the collaborator's signature", outcome: "no-match", files: [{ path: "store.test.ts", source: "import { vi } from 'vitest'; interface Store { save(id: string): Promise<{ ok: boolean }> } const save = vi.fn<Store['save']>().mockResolvedValue({ ok: true });" }], focusPath: "store.test.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
