import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-error-message-dispatch.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, typed, untyped } from "./_tester.js";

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
        filename: "src/stringified-union.ts",
        code: `
          export function isReady(value: string | number | Error): boolean {
            return String(value) === "ready";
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
      {
        filename: "src/else-branch-non-error.ts",
        code: `
          interface ChatEvent { readonly message: string; }
          export function handle(item: ChatEvent | Error): boolean {
            if (item instanceof Error) {
              throw item;
            } else {
              return item.message.includes("@bot");
            }
          }
        `,
      },
      {
        filename: "src/negated-instanceof-non-error.ts",
        code: `
          interface ChatEvent { readonly message: string; }
          export function mentionsBot(item: ChatEvent | Error): boolean {
            return !(item instanceof Error) && item.message.includes("@bot");
          }
        `,
      },
      {
        filename: "src/emptiness-checks.ts",
        code: `
          export function hasMessage(err: Error): boolean {
            return err.message === "" || err.message.trim() !== "";
          }
        `,
      },
      {
        filename: "src/dynamic-dedup-set.ts",
        code: `
          export function track(err: Error): boolean {
            const seen = new Set<string>();
            if (!seen.has(err.message)) {
              seen.add(err.message);
              return true;
            }
            return false;
          }
        `,
      },
      {
        filename: "src/non-error-switch.ts",
        code: `
          interface ChatEvent { readonly message: string; }
          export function isPing(event: ChatEvent): boolean {
            switch (event.message) {
              case "ping":
                return true;
              default:
                return false;
            }
          }
        `,
      },
      {
        filename: "src/cyclic-initializers.ts",
        code: `
          export function cyclic(err: Error): boolean {
            var a: any = b;
            var b: any = a;
            var re: any = re;
            return a.includes("404") || re.test(err.message);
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
      {
        filename: "src/exact-equality.ts",
        code: `
          export function isLeaseLost(error: unknown): boolean {
            return error instanceof Error && error.message === "lease_lost";
          }
          export function isOther(error: Error): boolean {
            return error.message !== "not_found";
          }
        `,
        errors: [
          { messageId: "noErrorMessageDispatch" },
          { messageId: "noErrorMessageDispatch" },
        ],
      },
      {
        filename: "src/switch-direct-and-aliased.ts",
        code: `
          export function mapDirect(error: Error): string {
            switch (error.message) {
              case "timeout":
                return "retry";
              default:
                return "fatal";
            }
          }
          export function mapAliased(error: unknown): string {
            if (!(error instanceof Error)) return "unknown";
            const code = error.message;
            switch (code) {
              case "lease_lost":
                return "retry";
              default:
                return "fatal";
            }
          }
        `,
        errors: [
          { messageId: "noErrorMessageDispatch" },
          { messageId: "noErrorMessageDispatch" },
        ],
      },
      {
        filename: "src/regex-exec.ts",
        code: `
          export function parseStatus(error: Error): string | undefined {
            const match = /^Upstream HTTP (\\d{3})$/u.exec(error.message);
            return match?.[1];
          }
          export function parsePair(error: unknown): string {
            const message = error instanceof Error ? error.message : "unknown";
            const [, method, status] = /^Service ([a-z.]+) HTTP (\\d{3})$/iu.exec(message) ?? [];
            return method && status ? \`\${method}_\${status}\` : "unknown";
          }
        `,
        errors: [
          { messageId: "noErrorMessageDispatch" },
          { messageId: "noErrorMessageDispatch" },
        ],
      },
      {
        filename: "src/index-of-and-search.ts",
        code: `
          export function isNotFound(err: Error): boolean {
            return err.message.indexOf("404") !== -1;
          }
          export function isTimedOut(err: Error): boolean {
            return err.message.search(/timeout/i) >= 0;
          }
        `,
        errors: [
          { messageId: "noErrorMessageDispatch" },
          { messageId: "noErrorMessageDispatch" },
        ],
      },
      {
        filename: "src/static-collections.ts",
        code: `
          const KNOWN_SET = new Set(["empty_response", "response_too_large"]);
          const KNOWN_MAP = new Map([["timeout", "retry"]]);
          export function classify(err: Error): string {
            if (["empty", "too_large"].includes(err.message)) return "invalid";
            if (KNOWN_SET.has(err.message)) return "known";
            return KNOWN_MAP.get(err.message) ?? "unknown";
          }
        `,
        errors: [
          { messageId: "noErrorMessageDispatch" },
          { messageId: "noErrorMessageDispatch" },
          { messageId: "noErrorMessageDispatch" },
        ],
      },
      {
        filename: "src/alias-shapes.ts",
        code: `
          export function fromDestructure(err: Error): boolean {
            const { message } = err;
            return message.startsWith("Load failed");
          }
          export function fromNormalizedConditional(err: unknown): boolean {
            const msg = (err instanceof Error ? err.message : String(err)).toLowerCase();
            return msg.includes("timeout");
          }
          export function fromNullishFallback(err: Error): boolean {
            const msg = err.message ?? "";
            return msg.includes("404");
          }
        `,
        errors: [
          { messageId: "noErrorMessageDispatch" },
          { messageId: "noErrorMessageDispatch" },
          { messageId: "noErrorMessageDispatch" },
        ],
      },
      {
        filename: "src/syntactic-guards.ts",
        code: `
          export function earlyReturn(err: unknown): boolean {
            if (!(err instanceof Error)) return false;
            return err.message.startsWith("cursor_");
          }
          export function negatedOrGuard(err: unknown): void {
            if (!(err instanceof Error) || !err.message.includes("conflict")) throw err;
          }
        `,
        errors: [
          { messageId: "noErrorMessageDispatch" },
          { messageId: "noErrorMessageDispatch" },
        ],
      },
      {
        filename: "src/type-level-completeness.ts",
        code: `
          export function onIntersection(err: Error & { status?: number }): boolean {
            return err.message.includes("denied");
          }
          export function onConstrainedGeneric<E extends Error>(err: E): boolean {
            return err.message.includes("conflict");
          }
        `,
        errors: [
          { messageId: "noErrorMessageDispatch" },
          { messageId: "noErrorMessageDispatch" },
        ],
      },
    ],
  }),
);

ruleTester().run(
  "no-error-message-dispatch (untyped)",
  rule,
  untyped({
    valid: [
      {
        filename: "src/untyped-negated-guard.ts",
        code: `
          export function mentionsBot(item: unknown): boolean {
            return !(item instanceof Error) && (item as { message: string }).message.includes("@bot");
          }
        `,
      },
      {
        filename: "src/untyped-shadowed-error-type.ts",
        code: `
          interface Error { readonly message: string; }
          export function isPing(err: Error): boolean {
            return err.message.includes("ping");
          }
        `,
      },
      {
        filename: "src/untyped-stringified-value.ts",
        code: `
          export function isCode(body: { otp: unknown }): boolean {
            return /^\\d{4}$/u.test(String(body.otp));
          }
        `,
      },
      {
        filename: "src/untyped-shadowed-string.ts",
        code: `
          import { String } from "./codes";
          export function runSafe(fn: () => void): boolean {
            try {
              fn();
              return true;
            } catch (error) {
              return String(error) === "E_BUSY";
            }
          }
        `,
      },
      {
        filename: "src/untyped-stringified-error-log.ts",
        code: `
          export function runSafe(fn: () => void): void {
            try {
              fn();
            } catch (error) {
              console.error(String(error));
            }
          }
        `,
      },
    ],
    invalid: [
      {
        filename: "src/untyped-catch.ts",
        code: `
          export function runSafe(fn: () => void): boolean {
            try {
              fn();
              return true;
            } catch (err) {
              return (err as Error).message.includes("retry");
            }
          }
        `,
        errors: [{ messageId: "noErrorMessageDispatch" }],
      },
      {
        filename: "src/untyped-stringified-catch.ts",
        code: `
          export function migrate(fn: () => void): void {
            try {
              fn();
            } catch (error) {
              if (String(error).includes("duplicate column")) return;
              if (!/no such table/iu.test(String(error))) throw error;
              if (/constraint/iu.test(String((error as Error).message ?? error))) return;
              const reason = String(error).toLowerCase();
              if (reason.startsWith("error: busy")) return;
            }
          }
        `,
        errors: [
          { messageId: "noErrorMessageDispatch", line: 6 },
          { messageId: "noErrorMessageDispatch", line: 7 },
          { messageId: "noErrorMessageDispatch", line: 8 },
          { messageId: "noErrorMessageDispatch", line: 10 },
        ],
      },
      {
        filename: "src/untyped-message-beside-stringified-value.ts",
        code: `
          export function isBusy(body: { detail?: unknown }, err: Error): boolean {
            const message = body.detail ? String(body.detail) : err.message;
            return message.includes("busy");
          }
        `,
        errors: [{ messageId: "noErrorMessageDispatch", data: { target: "err.message" } }],
      },
      {
        filename: "src/untyped-early-return.ts",
        code: `
          export function isCursor(err: unknown): boolean {
            if (!(err instanceof Error)) return false;
            return err.message.startsWith("cursor_");
          }
        `,
        errors: [{ messageId: "noErrorMessageDispatch" }],
      },
      {
        filename: "src/untyped-conditional-alias.ts",
        code: `
          export function parsePair(error: unknown): string | undefined {
            const message = error instanceof Error ? error.message : "unknown";
            return /^HTTP (\\d{3})$/u.exec(message)?.[1];
          }
        `,
        errors: [{ messageId: "noErrorMessageDispatch" }],
      },
      {
        filename: "src/untyped-explicit-error-annotation.ts",
        code: `
          export function isTimeout(err: Error): boolean {
            return err.message === "timeout";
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
