/** @fileoverview no-per-call-client — Inject clients that are reconstructed for each instance method call. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_PER_CALL_CLIENT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Inject clients that are reconstructed for each instance method call.",
  rationale: "A client constructed for each method call duplicates dependency wiring and makes the class decide the client's configuration and lifetime.",
  remediation: "Construct the client at the composition boundary and inject it. Preserve credentials, request scope and any intentionally per-call resource ownership.",
  category: "architecture",
  autofix: "none",
  limitations: [
    "Checks a relative or first-party workspace Client or Api import used in an instance method, followed immediately by a member call or retained only in a local const used for member calls in that method.",
    "Escaping clients, module helpers, static methods, constructors, tests and generated code are excluded.",
  ],
  examples: [
    {
      id: "review-change",
      title: "Each service call constructs the same configured client",
      outcome: "match",
      files: [{ path: "service.ts", source: "import { ApiClient } from './api.js'; class Service { read() { return new ApiClient(settings).read(); } }" }],
      focusPath: "service.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "explicit-contract",
      title: "The composition boundary supplies the configured client",
      outcome: "no-match",
      files: [{ path: "service.ts", source: "import { ApiClient } from './api.js'; class Service { #client: ApiClient; constructor(client: ApiClient) { this.#client = client; } read() { return this.#client.read(); } }" }],
      focusPath: "service.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
