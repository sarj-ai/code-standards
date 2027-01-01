// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-monotonic-for-elapsed-time.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-monotonic-for-elapsed-time", rule, {
  valid: [
  "import { it, vi as timers } from 'vitest'; it('measures virtual time', () => { timers.useFakeTimers({ toFake: ['Date'] }); const start = Date.now(); timers.setSystemTime(Date.now() + 100); consume(Date.now() - start); });",
  "import { test, vi as timers } from 'vitest'; timers.useFakeTimers(); test('measures virtual time', () => { const start = Date.now(); consume(Date.now() - start); });",
  "import { beforeEach, it, vi as timers } from 'vitest'; beforeEach(() => { timers.useFakeTimers({ now: 0 }); }); it('measures virtual time', () => { const start = Date.now(); consume(Date.now() - start); });",
  "const start = performance.now(); consume(performance.now() - start);",
  "const start = Date.now(); publish(start); consume(Date.now() - start);",
  "export const start = Date.now(); consume(Date.now() - start);",
  "let start = Date.now(); start = other; consume(Date.now() - start);",
  "function run(Date: { now(): number }) { const start = Date.now(); consume(Date.now() - start); }",
  "const timestamp = Date.now(); publish(timestamp);",
  "const start = Date.now(); consume(otherClock() - start);",
  "Date.now = mocked; const start = Date.now(); consume(Date.now() - start);",
  "const start = Date.now(); change(Date); consume(Date.now() - start);",
  "const start = Date.now(); const elapsed = start - Date.now();"
],
  invalid: [
  {
    code: "import { it, vi as timers } from 'vitest'; it('measures elapsed time', () => { timers.useFakeTimers({ toFake: ['setTimeout'] }); const start = Date.now(); consume(Date.now() - start); });",
    filename: "elapsed.test.ts",
    errors: [{ messageId: "preferMonotonicForElapsedTime" }],
  },
  {
    code: "import { it, vi as timers } from 'vitest'; it('measures elapsed time', () => { const timers = localTimers; timers.useFakeTimers(); const start = Date.now(); consume(Date.now() - start); });",
    filename: "elapsed.test.ts",
    errors: [{ messageId: "preferMonotonicForElapsedTime" }],
  },
  {
    code: "import { vi as timers } from 'vitest'; timers.useFakeTimers(); const start = Date.now(); consume(Date.now() - start);",
    filename: "elapsed.test.ts",
    errors: [{ messageId: "preferMonotonicForElapsedTime" }],
  },
  {
    "code": "const start = Date.now(); consume(Date.now() - start);",
    "errors": [
      {
        "messageId": "preferMonotonicForElapsedTime"
      }
    ]
  },
  {
    "code": "async function run() { const start = Date.now(); await work(); return Date.now() - start; }",
    "errors": [
      {
        "messageId": "preferMonotonicForElapsedTime"
      }
    ]
  },
  {
    "code": "const start = Date.now(); consume(Date.now() - start); consume(Date.now() - start);",
    "errors": [
      {
        "messageId": "preferMonotonicForElapsedTime"
      }
    ]
  },
  {
    "code": "const start = (Date.now()); consume((Date.now()) - (start));",
    "errors": [
      {
        "messageId": "preferMonotonicForElapsedTime"
      }
    ]
  }
],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-monotonic-for-elapsed-time"])).resolves.toBeGreaterThan(0);
});

const polling = (
  duration: string,
  body: string,
  { prefix = "", parameters = "" } = {},
) => `${prefix} function poll(${parameters}) { const deadline = ${duration}; ${body} }`;
const directLoop = "while (Date.now() < deadline) pollAgain();";
const errors = [{ messageId: "preferMonotonicForElapsedTime" }];

ruleTester().run("prefer-monotonic-for-elapsed-time polling deadlines", rule, {
  valid: [
    polling("Date.now() + '500'", directLoop),
    polling("Date.now() + duration", directLoop, { parameters: "duration: string | number" }),
    polling("Date.now() + duration", directLoop, { parameters: "duration?: number" }),
    polling("Date.now() + duration", `duration = getDuration(); ${directLoop}`, { parameters: "duration: number" }),
    polling("Date.now() + 500", "persist(deadline); " + directLoop),
    polling("Date.now() + 500", "return deadline - Date.now();"),
    polling("Date.now() + 500", "while (Date.now() < deadline) use(performance.now() - deadline);"),
    polling("Date.now() + 500", "const step = () => Date.now() < deadline; while (step()) pollAgain();"),
    polling("Date.now() + 500", "while (polling()) if (Date.now() < deadline) pollAgain();"),
    polling("Date.now() + 500", "return Date.now() >= deadline;"),
    polling("Date.now() + 500", directLoop, { parameters: "Date: { now(): number }" }),
    polling("Date.now() + 500", "Date.now = mockClock; " + directLoop),
    "let deadline = Date.now() + 500; while (Date.now() < deadline) pollAgain();",
    "function poll() { while (pending()) { const deadline = Date.now() + 500; if (Date.now() >= deadline) break; } }",
    "function poll() { const deadline = Date.now() + 500; while (pending()) { switch (status()) { case 1: if (Date.now() >= deadline) break; } } }",
    polling("Date.now() + 500", "while (pending()) { try { if (Date.now() >= deadline) throw new Error('expired'); } catch { retry(); } }"),
    polling("Date.now() + 500", "while (pending()) { try { if (Date.now() >= deadline) return; } finally { if (needsRetry()) continue; } }"),
    polling("Date.now() + 500", "while (pending()) { if (Date.now() >= deadline) { if (needsRetry()) continue; return; } }"),
    "export const expiry = Date.now() + 500; export const expired = () => Date.now() >= expiry;",
    { code: polling("Date.now() + 500", directLoop), filename: "poll.generated.ts" },
    {
      code: "import { it, vi as timers } from 'vitest'; it('advances virtual time', () => { timers.useFakeTimers(); const deadline = Date.now() + 500; while (Date.now() < deadline) timers.advanceTimersByTime(100); });",
      filename: "elapsed.test.ts",
    },
  ],
  invalid: [
    { code: polling("Date.now() + 500", directLoop), errors },
    { code: "function poll() { for (const deadline = Date.now() + 500; Date.now() < deadline;) pollAgain(); }", errors },
    { code: polling("500 + Date.now()", "while (pending() && deadline > Date.now()) pollAgain();"), errors },
    {
      code: polling("Date.now() + WAIT_MS", "for (;;) { if (done() || Date.now() >= deadline) return; }", {
        prefix: "const WAIT_MS = 500;",
      }),
      errors,
    },
    {
      code: polling("Date.now() + waitMs", "for (; Date.now() <= deadline;) consume(deadline - Date.now());", {
        parameters: "waitMs: number = 500",
      }),
      errors,
    },
    {
      code: polling("Date.now() + 500", "do { if (Date.now() >= deadline) break; } while (retry());"),
      errors,
    },
  ],
});
