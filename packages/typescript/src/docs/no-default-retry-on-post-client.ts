/** @fileoverview no-default-retry-on-post-client — document why POST-only RPC clients must not default retry to true. */

import type { RuleDocumentation } from "../documentation.js";

const FOCUS = "src/clients/rpc-client.ts";

export const NO_DEFAULT_RETRY_ON_POST_CLIENT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not default retry to true in a POST-only HTTP client.",
  rationale:
    "RPC APIs that send both reads and mutations over POST cannot safely retry every call after a timeout or 5xx response. Defaulting retry to true causes mutating POST requests to be replayed and applied twice.",
  remediation:
    "Make retries opt-in using an explicit allow-list of read-only or idempotent endpoints (for example RETRYABLE_READ_ENDPOINTS.has(endpoint)) or default retry to false.",
  category: "correctness",
  limitations: [
    "Checks classes in non-test, non-generated files whose request objects send POST and do not send GET or other HTTP methods.",
    "Reports retry options defaulted to literal true via `?? true`, `|| true`, or `retry = true`.",
    "Abstains on multi-method HTTP clients, dynamic HTTP method dispatch, standalone functions outside a client class, and boolean defaults expressed indirectly.",
  ],
  examples: [
    {
      id: "post-client-default-retry-true",
      title: "A POST-only RPC client enables retries by default",
      outcome: "match",
      files: [
        {
          path: FOCUS,
          source: `export class RpcClient {
  async #post(endpoint: string, body: Record<string, unknown>, options?: { retry?: boolean }): Promise<unknown> {
    return this.#postAttempt(endpoint, body, options?.retry ?? true, 0);
  }

  async #postAttempt(endpoint: string, body: Record<string, unknown>, retry: boolean, attempt: number): Promise<unknown> {
    const response = await fetch(\`https://api.example.test/\${endpoint}\`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!response.ok && retry && attempt < 2) {
      return this.#postAttempt(endpoint, body, retry, attempt + 1);
    }
    return response.json();
  }
}
`,
        },
      ],
      focusPath: FOCUS,
      expectedCount: 1,
      public: true,
    },
    {
      id: "post-client-allowlist-retry",
      title: "Retries are opt-in via an explicit allow-list of read endpoints",
      outcome: "no-match",
      files: [
        {
          path: FOCUS,
          source: `const RETRYABLE_READ_ENDPOINTS = new Set(["record.info", "record.list"]);

export class RpcClient {
  async #post(endpoint: string, body: Record<string, unknown>): Promise<unknown> {
    return this.#postAttempt(endpoint, body, RETRYABLE_READ_ENDPOINTS.has(endpoint), 0);
  }

  async #postAttempt(endpoint: string, body: Record<string, unknown>, retry: boolean, attempt: number): Promise<unknown> {
    const response = await fetch(\`https://api.example.test/\${endpoint}\`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!response.ok && retry && attempt < 2) {
      return this.#postAttempt(endpoint, body, retry, attempt + 1);
    }
    return response.json();
  }
}
`,
        },
      ],
      focusPath: FOCUS,
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
