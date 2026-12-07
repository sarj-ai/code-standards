/** @fileoverview prefer-injected-collaborator — Inject a collaborator constructed from dependencies the consumer already has. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_INJECTED_COLLABORATOR_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Inject a collaborator constructed from dependencies the consumer already has.",
  rationale: "Constructing a new operational dependency from injected arguments hides its lifetime and prevents callers from substituting that dependency directly.",
  remediation: "Construct the collaborator at the application composition boundary with the intended lifetime and inject it into the consumer.",
  category: "architecture",
  autofix: "none",
  limitations: [
    "Checks a direct constructor assignment to a collaborator field that has an observed operation call. The constructor must be imported from a relative or first-party workspace module and each argument must be drawn from an injected input or retained field.",
    "Framework subclasses, composition-directory modules, generated code, tests and construction with operation-time inputs are excluded.",
  ],
  examples: [
    {
      id: "review-change",
      title: "The consumer constructs an imported service using its injected repository",
      outcome: "match",
      files: [{ path: "service.ts", source: "import { BillingService } from './billing.js'; class Job { #billing: BillingService; constructor(repo: Repo) { this.#billing = new BillingService(repo); } run() { this.#billing.run(); } }" }],
      focusPath: "service.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "explicit-contract",
      title: "The consumer accepts the service capability directly",
      outcome: "no-match",
      files: [{ path: "service.ts", source: "interface Billing { run(): void } class Job { #billing: Billing; constructor(billing: Billing) { this.#billing = billing; } run() { this.#billing.run(); } }" }],
      focusPath: "service.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
