/** @fileoverview prefer-whole-object-assertion — the documentation and executable examples of `@sarj/prefer-whole-object-assertion`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_WHOLE_OBJECT_ASSERTION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Collapse consecutive assertions on one object into a whole-object assertion so related mismatches are reported together.",
  rationale: "One whole-object assertion presents related expectations together and produces a complete structural diff.",
  remediation: "Consider one `toMatchObject` assertion for ordinary data objects. Preserve missing-property checks, identity, and getter or proxy behavior when deciding whether to combine assertions.",
  category: "testing",
  aliases: ["strict-test-assertions"],
  autofix: "none",
  limitations: [
    "Undefined-property assertions are excluded because whole-object matching can require previously absent properties. An adjacent direct assertion of a literal exact length excludes an indexed run.",
    "A leading awaited Vitest `vi.waitFor` excludes the run when a parameterless inline callback is its only argument, the callback directly asserts the length of the same local const, and the literal length equals the number of indexed assertions.",
    "The awaited form requires one named Vitest mock API import kept local to direct calls to recognized Vitest methods. The file may use the results of `fn` and `mocked`; other recognized calls must discard their results. Other Vitest mock API imports, dynamic imports that may load Vitest, and local Vitest module mocks keep the run reportable. Reads of ambient runner aliases, host global objects, or dynamic code loaders also keep it reportable.",
    "Other length checks and intentional prefix contracts remain manual review. Grouping can change observable getter or proxy reads, so fixes are manual.",
  ],
  examples: [
    { id: "whole-object", title: "Assert the object once", outcome: "no-match", files: [{ path: "src/user.test.ts", source: "expect(user).toMatchObject({ id: 1, name: 'Ada' });" }], focusPath: "src/user.test.ts", expectedCount: 0, public: true },
    { id: "member-run", title: "Consider grouping related data properties", outcome: "match", files: [{ path: "src/user.test.ts", source: "expect(user.id).toBe(1);\nexpect(user.name).toBe('Ada');" }], focusPath: "src/user.test.ts", expectedCount: 1, public: true },
    { id: "indexed-prefix", scenarioId: "array-length", title: "Review the collection contract before combining indexed assertions", outcome: "match", files: [{ path: "src/user.test.ts", source: "expect(users[0]).toEqual('Ada');\nexpect(users[1]).toEqual('Grace');" }], focusPath: "src/user.test.ts", expectedCount: 1, public: true },
    { id: "length-and-prefix", scenarioId: "array-length", title: "A separate exact length can accompany an intentional prefix contract", outcome: "no-match", files: [{ path: "src/user.test.ts", source: "expect(users).toHaveLength(3);\nexpect(users[0]).toEqual('Ada');\nexpect(users[1]).toEqual('Grace');" }], focusPath: "src/user.test.ts", expectedCount: 0, public: true },
    { id: "awaited-length-and-items", title: "Wait for the expected item count before checking the items", outcome: "no-match", files: [{ path: "src/user.test.ts", source: "import { expect, vi } from 'vitest';\nconst users = collectUsers();\nawait vi.waitFor(() => expect(users).toHaveLength(2));\nexpect(users[0]).toEqual('Ada');\nexpect(users[1]).toEqual('Grace');" }], focusPath: "src/user.test.ts", expectedCount: 0, public: false },
  ],
} as const satisfies RuleDocumentation;
