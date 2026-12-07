/** @fileoverview prefer-stub-env-in-tests — documentation and executable examples for scoped environment changes. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_STUB_ENV_IN_TESTS_DOCUMENTATION = {
  summary: "Use vi.stubEnv for process environment changes in Vitest tests.",
  rationale: "The process environment is shared across tests. A direct write can survive an assertion or setup failure and make another test depend on execution order.",
  remediation: "Set or clear the key with vi.stubEnv, and restore tracked keys with vi.unstubAllEnvs in the matching teardown. Restore a hoisted file-wide fixture after the last test in the file.",
  category: "testing",
  defaultLevel: "warning",
  limitations: ["Requires a runtime Vitest import in the test file. Checks direct mutation of process environment entries through an unshadowed process global or a Node process import. Reads and mutations of isolated dependency objects are excluded."],
  examples: [
    { id: "test-leaks-env", title: "A direct write changes shared process state", outcome: "match", files: [{ path: "config.test.ts", source: "import { it } from 'vitest'; it('reads debug mode', () => { process.env.DEBUG_MODE = 'true'; readConfig(); });" }], focusPath: "config.test.ts", expectedCount: 1, public: true },
    { id: "tracked-env-stub", title: "Track and restore the changed key", outcome: "no-match", files: [{ path: "config.test.ts", source: "import { afterEach, it, vi } from 'vitest'; afterEach(() => vi.unstubAllEnvs()); it('reads debug mode', () => { vi.stubEnv('DEBUG_MODE', 'true'); readConfig(); });" }], focusPath: "config.test.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
