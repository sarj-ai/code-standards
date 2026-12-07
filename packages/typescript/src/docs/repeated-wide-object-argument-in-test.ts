/** @fileoverview repeated-wide-object-argument-in-test — documentation and executable examples for repeated wide test inputs. */

import type { RuleDocumentation } from "../documentation.js";

export const REPEATED_WIDE_OBJECT_ARGUMENT_IN_TEST_DOCUMENTATION = {
  summary: "Use a typed fixture for wide object arguments repeated across Vitest cases.",
  rationale: "Large object arguments can obscure which inputs matter to a case and duplicate defaults in several places.",
  remediation: "Create a typed fixture factory that supplies shared fields and accepts deliberate case-specific overrides.",
  category: "testing",
  defaultLevel: "warning",
  limitations: ["Checks direct calls to the same named binding in three or more Vitest cases when the same argument position supplies at least seven identical literal keys. Spread properties, methods, dynamic keys and method calls are outside the measured scope."],
  examples: [
    { id: "repeated-customer-shape", title: "Three cases repeat the same large input shape", outcome: "match", files: [{ path: "call.test.ts", source: "import { it } from 'vitest'; import { createCall } from './calls'; it('accepts dialing', () => createCall({ id, orgId, agentId, startedAt, endedAt, direction, status: 'dialing' })); it('accepts ended', () => createCall({ id, orgId, agentId, startedAt, endedAt, direction, status: 'ended' })); it('accepts failed', () => createCall({ id, orgId, agentId, startedAt, endedAt, direction, status: 'failed' }));" }], focusPath: "call.test.ts", expectedCount: 1, public: true },
    { id: "named-case-overrides", title: "A checked fixture exposes each changed field", outcome: "no-match", files: [{ path: "call.test.ts", source: "import { it } from 'vitest'; import { createCall } from './calls'; it('accepts dialing', () => createCall(callFixture({ status: 'dialing' }))); it('accepts ended', () => createCall(callFixture({ status: 'ended' }))); it('accepts failed', () => createCall(callFixture({ status: 'failed' })));" }], focusPath: "call.test.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
