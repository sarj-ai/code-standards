/** @fileoverview no-unsafe-test-double-cast — the documentation and executable examples of `@sarj/no-unsafe-test-double-cast`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNSAFE_TEST_DOUBLE_CAST_DOCUMENTATION = {
  summary: "Disallow object fixtures and mock-backed doubles that bypass type contracts through unsafe assertions.",
  rationale: "Asserting an object through unknown or never lets a test use incomplete values. Missing data, schema defaults, and stale collaborator members can go undetected as production contracts change.",
  remediation: "Use the real schema or a typed fixture to construct the value. For a collaborator, define the smallest injected port and implement a typed recording fake.",
  category: "testing",
  autofix: "safe",
  limitations: ["Checks direct object literals cast through unknown or to never in maintained test files. Other values must carry a proven Vitest/Jest fn or spyOn call through unknown, optionally behind mock configuration calls or an earlier unreassigned const. Mutable, imported or parameter value aliases and dynamic API replacements are not inferred.",
    "Automatic fixes remove only erased double assertions on an unused private unannotated const initialized by a plain object containing primitive literals, nested plain objects and zero-argument canonical mock fn calls. Every erased named/generic/namespace binding must retain an independent exported type use outside self references and other erasable annotations. They retain the original runtime expression; exports, reads, contextual functions, generic mock factories, spreads, accessors, comments, scripts, declaration files and eval remain manual."],
  examples: [
    { id: "typed-recording-fake", title: "Use a typed recording fake", outcome: "no-match", files: [{ path: "service.test.ts", source: "const client = { read: async () => ({ id: '1' }) } satisfies Pick<Client, 'read'>;" }], focusPath: "service.test.ts", expectedCount: 0, public: true },
    { id: "mock-backed-double-cast", title: "Do not hide a partial mock behind unknown", outcome: "match", files: [{ path: "service.test.ts", source: "import { vi } from 'vitest'; const client = { read: vi.fn() } as unknown as Client;" }], focusPath: "service.test.ts", expectedCount: 1, public: true },
    { id: "partial-object-fixture", scenarioId: "validated-value", title: "Build the test value through the real schema", outcome: "match", files: [{ path: "schema.test.ts", source: "const call = { id: 'c1' } as unknown as Call;" }], focusPath: "schema.test.ts", expectedCount: 1, public: true },
    { id: "validated-object-fixture", scenarioId: "validated-value", title: "Keep schema validation and defaults in test fixtures", outcome: "no-match", files: [{ path: "schema.test.ts", source: "const call = CallSchema.parse({ id: 'c1', status: 'ended' });" }], focusPath: "schema.test.ts", expectedCount: 0, public: true },
    { id: "safe-autofix", title: "Retain an unused private mock object's actual inferred shape", outcome: "match", files: [{ path: "service.test.ts", source: "import { vi } from 'vitest'; interface Client { read(): string } export type RetainedClient = Client; const client = { read: vi.fn() } as unknown as Client;" }], fixedFiles: [{ path: "service.test.ts", source: "import { vi } from 'vitest'; interface Client { read(): string } export type RetainedClient = Client; const client = { read: vi.fn() };" }], focusPath: "service.test.ts", expectedCount: 1 },
  ],
} as const satisfies RuleDocumentation;
