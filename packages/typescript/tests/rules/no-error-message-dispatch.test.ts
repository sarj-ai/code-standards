import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-error-message-dispatch.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, typed } from "./_tester.js";

ruleTester().run(
  "no-error-message-dispatch",
  rule,
  typed({
    valid: [
      {
        filename: "src/typed-error.ts",
        code: `
          class NotFoundError extends Error {
            readonly code = "NOT_FOUND";
          }
          export function isMissing(err: unknown): boolean {
            return err instanceof NotFoundError;
          }
        `,
      },
      {
        filename: "src/logging-message.ts",
        code: `
          export function logError(err: Error): void {
            console.error(err.message.slice(0, 120));
          }
        `,
      },
      {
        filename: "src/chat-message.ts",
        code: `
          interface ChatEvent { readonly message: string; }
          export function mentionsBot(event: ChatEvent): boolean {
            return event.message.includes("@bot");
          }
        `,
      },
      {
        filename: "src/errors.test.ts",
        code: `
          export function is404(err: Error): boolean {
            return err.message.includes("404");
          }
        `,
      },
    ],
    invalid: [
      {
        filename: "src/includes-in-if.ts",
        code: `
          export function classify(err: Error): string {
            if (err.message.includes("404")) return "not_found";
            return "unknown";
          }
        `,
        errors: [{ messageId: "noErrorMessageDispatch" }],
      },
      {
        filename: "src/starts-with-instanceof.ts",
        code: `
          export function classify(error: unknown): string {
            return error instanceof Error && error.message.startsWith("cursor_") ? "cursor" : "other";
          }
        `,
        errors: [{ messageId: "noErrorMessageDispatch" }],
      },
      {
        filename: "src/catch-regex-alias.ts",
        code: `
          export function save(run: () => void): boolean {
            try {
              run();
              return true;
            } catch (err) {
              const msg = err instanceof Error ? err.message : String(err);
              if (/duplicate|409/i.test(msg)) return false;
              throw err;
            }
          }
        `,
        errors: [{ messageId: "noErrorMessageDispatch" }],
      },
      {
        filename: "src/boolean-flag-var.ts",
        code: `
          export function handle(err: Error): void {
            const isTimeout = err.name === "TimeoutError" || err.message.includes("timed out");
            if (isTimeout) console.warn("retry");
          }
        `,
        errors: [{ messageId: "noErrorMessageDispatch" }],
      },
      {
        filename: "src/normalized-ends-with.ts",
        code: `
          export function isFetchFailure(error: TypeError): boolean {
            return error.message.toLowerCase().endsWith("fetch failed");
          }
        `,
        errors: [{ messageId: "noErrorMessageDispatch" }],
      },
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-error-message-dispatch"])).resolves.toBeGreaterThan(0);
});
