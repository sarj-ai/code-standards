/** @fileoverview repeated-test-composition — documentation and executable examples for sharing repeated test setup. */

import type { RuleDocumentation } from "../documentation.js";

export const REPEATED_TEST_COMPOSITION_DOCUMENTATION = {
  summary: "Factor repeated collaborator construction shared by sibling Vitest tests.",
  rationale: "Repeated collaborator wiring hides the inputs specific to each test and can drift when the dependency changes.",
  remediation: "Extract a typed fixture factory. Call it at the same setup point and keep scenario inputs explicit.",
  category: "testing",
  defaultLevel: "warning",
  limitations: ["Checks the same constructor and argument text in at least three sibling tests within one Vitest suite. The constructor must resolve to a declared or imported binding, and occur in a direct const initializer with two or more arguments."],
  examples: [
    { id: "repeated-store-construction", title: "Sibling tests repeat store setup", outcome: "match", files: [{ path: "checkout.test.ts", source: "import { describe, it } from 'vitest'; import { Checkout } from './checkout'; describe('checkout', () => { it('quotes', () => { const checkout = new Checkout(store, clock); quote(checkout); }); it('charges', () => { const checkout = new Checkout(store, clock); charge(checkout); }); it('refunds', () => { const checkout = new Checkout(store, clock); refund(checkout); }); });" }], focusPath: "checkout.test.ts", expectedCount: 1, public: true },
    { id: "typed-checkout-factory", title: "Reuse the setup while preserving each test's inputs", outcome: "no-match", files: [{ path: "checkout.test.ts", source: "import { describe, it } from 'vitest'; import { Checkout } from './checkout'; const makeCheckout = () => new Checkout(store, clock); describe('checkout', () => { it('quotes', () => quote(makeCheckout())); it('charges', () => charge(makeCheckout())); it('refunds', () => refund(makeCheckout())); });" }], focusPath: "checkout.test.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
