import rule from "../../src/rules/no-magic-arithmetic.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-magic-arithmetic", rule, {
  valid: [
    "function earlier(now: Date, hours: number) { const MS_PER_HOUR = 60 * 60 * 1000; return new Date(now.getTime() - hours * MS_PER_HOUR); }",
    "function start() { return AbortSignal.timeout(TIMEOUT_MS); }",
    "function start(AbortSignal, fast) { return AbortSignal.timeout(fast ? 420 : 820); }",
    "function retry(count) { return AbortSignal.timeout(count * 5 ? RETRY_MS : INITIAL_MS); }",
    "function draw(wide) { setTimeout(paint, wide ? FRAME_MS : 0, wide ? 960 : 480); }",
    "function draw(wide) { const schedule = [paint, FRAME_MS] as const; setTimeout(...schedule, wide ? 960 : 480); }",
    "function marker(now, late) { return new Date(now + (late ? 12 : 0) * TICKS * STEP_MS); }",
    "function start(setTimeout) { setTimeout(run, 1000); }",
    "function start() { const DELAY_MS = 2 ** 15; setTimeout(run, DELAY_MS); }",
    "function close(delay = 24 * 60 * 60) { return delay; }",
    "function sample(price) { return price * 0.85; }",
    "function sample(data) { return data.at(8); }",
    { filename: "src/clock.test.ts", code: "function run() { return AbortSignal.timeout(3000); }" },
  ],
  invalid: [
    { code: "function start() { return AbortSignal.timeout(5_000); }", errors: [{ messageId: "nameNumericFactor" }] },
    {
      code: "function start(fast) { return AbortSignal.timeout(fast ? 420 : 820); }",
      errors: [{ messageId: "nameNumericFactor" }, { messageId: "nameNumericFactor" }],
    },
    {
      code: "function draw(ready, fast, ...args) { setTimeout(paint, ready ? (fast ? 3 : 7) * FRAME_MS : 0, ...args); }",
      errors: [{ messageId: "nameNumericFactor" }, { messageId: "nameNumericFactor" }],
    },
    { code: "import { setTimeout as delay } from 'node:timers/promises'; async function wait() { await delay(300); }", errors: [{ messageId: "nameNumericFactor" }] },
    {
      code: "function earlier(now: Date, hours: number) { return new Date(now.getTime() - hours * 60 * 60 * 1000); }",
      errors: [{ messageId: "nameNumericFactor" }, { messageId: "nameNumericFactor" }, { messageId: "nameNumericFactor" }],
    },
  ],
});
