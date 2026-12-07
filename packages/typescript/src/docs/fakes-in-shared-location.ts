/** @fileoverview fakes-in-shared-location — documentation and executable examples for shared fake error contracts. */

import type { RuleDocumentation } from "../documentation.js";

export const FAKES_IN_SHARED_LOCATION_DOCUMENTATION = {
  summary: "Keep fake SDK error classes used by module mocks in shared test support.",
  rationale: "A fake error and its classifier encode the SDK error contract. Keeping duplicate versions in separate tests lets their fields and classification drift.",
  remediation: "Keep the fake error and its classifier together in a shared test-support module, or use the SDK's real testable error value.",
  category: "testing",
  defaultLevel: "warning",
  limitations: ["Checks a locally declared top-level named fake that extends the unshadowed Error class and is classified through instanceof inside a Vitest module factory. Shared support and scenario-local error classes fall outside this scope."],
  examples: [
    { id: "local-sdk-error-double", title: "Make the mocked SDK error shape reusable", outcome: "match", files: [{ path: "calls.test.ts", source: "import { vi } from 'vitest'; class FakeApiError extends Error {} vi.mock('sdk', () => ({ isApiError: (error: unknown) => error instanceof FakeApiError }));" }], focusPath: "calls.test.ts", expectedCount: 1, public: true },
    { id: "shared-sdk-error-double", title: "Reuse the error and classifier from test support", outcome: "no-match", files: [{ path: "calls.test.ts", source: "import { vi } from 'vitest'; import { isFakeApiError } from './test-support/api-errors'; vi.mock('sdk', () => ({ isApiError: isFakeApiError }));" }], focusPath: "calls.test.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
