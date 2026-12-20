// vitest: shared-module-graph
import { NO_DEFAULT_RETRY_ON_POST_CLIENT_DOCUMENTATION } from "../../src/docs/no-default-retry-on-post-client.js";
import rule from "../../src/rules/no-default-retry-on-post-client.js";
import { ruleTester } from "./_tester.js";

const rules = ruleTester();

rules.run("no-default-retry-on-post-client", rule, {
  valid: [
    NO_DEFAULT_RETRY_ON_POST_CLIENT_DOCUMENTATION.examples[1].files[0].source,
    `export class RpcClient {
      async #post(endpoint: string, body: Record<string, unknown>, options?: { retry?: boolean }) {
        return this.#send(endpoint, body, options?.retry ?? false);
      }
      async #send(endpoint: string, body: Record<string, unknown>, _retry: boolean) {
        return fetch(endpoint, { method: "POST", body: JSON.stringify(body) });
      }
    }`,
    `export class MultiMethodClient {
      async get(url: string, retry = true) {
        return fetch(url, { headers: { accept: "application/json" } });
      }
      async post(url: string, body: string, retry = true) {
        return fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body });
      }
    }`,
    {
      code: NO_DEFAULT_RETRY_ON_POST_CLIENT_DOCUMENTATION.examples[0].files[0].source,
      filename: "/repo/src/clients/rpc-client.test.ts",
    },
  ],
  invalid: [
    {
      code: NO_DEFAULT_RETRY_ON_POST_CLIENT_DOCUMENTATION.examples[0].files[0].source,
      errors: [{ messageId: "defaultRetryOnPost" }],
    },
    {
      code: `export class RpcClient {
        async post(endpoint: string, body: unknown, retry = true) {
          return fetch(endpoint, { method: "POST", body: JSON.stringify(body) });
        }
      }`,
      errors: [{ messageId: "defaultRetryOnPost" }],
    },
    {
      code: `export class RpcClient {
        async post(endpoint: string, body: unknown, { retry = true }: { retry?: boolean } = {}) {
          return fetch(endpoint, { method: "POST", body: JSON.stringify(body) });
        }
      }`,
      errors: [{ messageId: "defaultRetryOnPost" }],
    },
    {
      code: `export class RpcClient {
        async post(endpoint: string, body: unknown, options?: { retry?: boolean }) {
          const retry = options?.["retry"] ?? true;
          return fetch(endpoint, { ["method"]: "POST", body: JSON.stringify(body) });
        }
      }`,
      errors: [{ messageId: "defaultRetryOnPost" }],
    },
    {
      code: `export class RpcClient {
        async post(endpoint: string, body: unknown, { retry: shouldRetry = true }: { retry?: boolean } = {}) {
          return fetch(endpoint, { method: "POST", body: JSON.stringify(body) });
        }
      }`,
      errors: [{ messageId: "defaultRetryOnPost" }],
    },
  ],
});
