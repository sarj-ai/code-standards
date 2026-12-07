import rule from "../../src/rules/no-magic-arithmetic.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-magic-arithmetic", rule, {
  valid: [
    "function earlier(now: Date, hours: number) { const MS_PER_HOUR = 60 * 60 * 1000; return new Date(now.getTime() - hours * MS_PER_HOUR); }",
    "function start() { return AbortSignal.timeout(TIMEOUT_MS); }",
    "function start(setTimeout) { setTimeout(run, 1000); }",
    "function start() { const DELAY_MS = 2 ** 15; setTimeout(run, DELAY_MS); }",
    "function close(delay = 24 * 60 * 60) { return delay; }",
    "function sample(price) { return price * 0.85; }",
    "function sample(data) { return data.at(8); }",
    { filename: "src/clock.test.ts", code: "function run() { return AbortSignal.timeout(3000); }" },
  ],
  invalid: [
    { code: "function start() { return AbortSignal.timeout(5_000); }", errors: [{ messageId: "nameNumericFactor" }] },
    { code: "import { setTimeout as delay } from 'node:timers/promises'; async function wait() { await delay(300); }", errors: [{ messageId: "nameNumericFactor" }] },
    {
      code: "function earlier(now: Date, hours: number) { return new Date(now.getTime() - hours * 60 * 60 * 1000); }",
      errors: [{ messageId: "nameNumericFactor" }, { messageId: "nameNumericFactor" }, { messageId: "nameNumericFactor" }],
    },
  ],
});
