import rule from "../../src/rules/no-magic-arithmetic.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-magic-arithmetic", rule, {
  valid: [
    "function shift(s) { const DAY_MS = 86_400_000; return Date.parse(s) + 14 * DAY_MS; }",
    "function span(a, b) { return (Date.parse(b) - Date.parse(a)) / DAY_MS; }",
    "function span(a, b) { return (b - a) / 86_400_000; }",
    "function span(a) { return (Date.now() - clock.parse(a)) / 86_400_000; }",
    "function span(a) { return (Date.parse(a) + Date.now()) / 86_400_000; }",
    "function span(a) { return (Date.now() - Date.parse(a)) / (86_400_000 * count); }",
    "function shift(Date, s) { return Date.parse(s) + 14 * 86_400_000; }",
    "function shift(s) { return Date.parse(s) + 14 * 1000; }",
    "function shift(s) { return 86_400_000 - Date.parse(s); }",
    "function scale(s) { return 86_400_000 / (Date.now() - Date.parse(s)); }",
    "function earlier(now: Date, hours: number) { const MS_PER_HOUR = 60 * 60 * 1000; return new Date(now.getTime() - hours * MS_PER_HOUR); }",
    "function start() { return AbortSignal.timeout(TIMEOUT_MS); }",
    "function start() { return globalThis.AbortSignal.timeout(REQUEST_TIMEOUT_MS); }",
    "function label(globalThis) { return globalThis.AbortSignal.timeout(504); }",
    "function label(events) { return events.AbortSignal.timeout(504); }",
    "function label() { return telemetry.AbortSignal.timeout(504); }",
    "function stop() { return globalThis.AbortSignal.abort(403); }",
    "function label() { return globalThis.events.timeout(504); }",
    "function start() { return globalThis?.AbortSignal.timeout(3500); }",
    "function draw() { globalThis.setTimeout(paint, FRAME_MS, 960); }",
    "function start(AbortSignal, fast) { return AbortSignal.timeout(fast ? 420 : 820); }",
    "function start(AbortSignal) { return (AbortSignal as typeof AbortSignal).timeout(3500); }",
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
    {
      code: "function shift(s) { return Date.parse(s) + 14 * 86_400_000; }",
      errors: [{ messageId: "nameNumericFactor", line: 1, column: 49 }],
    },
    { code: "function shift(n) { return n * 86400000 + Date.now(); }", errors: [{ messageId: "nameNumericFactor" }] },
    { code: "function previous() { return Date.now() - 86_400_000; }", errors: [{ messageId: "nameNumericFactor" }] },
    {
      code: "function span(a, b) { return (Date.parse(b) - Date.parse(a)) / 86_400_000; }",
      errors: [{ messageId: "nameNumericFactor" }],
    },
    {
      code: "function age(s) { return ((Date.now() - Date['parse'](s)) as number) / (86_400_000 as number); }",
      errors: [{ messageId: "nameNumericFactor" }],
    },
    { code: "function start() { return AbortSignal.timeout(5_000); }", errors: [{ messageId: "nameNumericFactor" }] },
    {
      code: "function start() { return (AbortSignal as typeof AbortSignal).timeout(3500); }",
      errors: [{ messageId: "nameNumericFactor" }],
    },
    {
      code: "function start() { return globalThis.AbortSignal.timeout(3500); }",
      errors: [{ messageId: "nameNumericFactor", line: 1, column: 58 }],
    },
    {
      code: "function start(AbortSignal) { return globalThis['AbortSignal']['timeout'](3500); }",
      errors: [{ messageId: "nameNumericFactor" }],
    },
    {
      code: "function start() { return ((globalThis satisfies typeof globalThis).AbortSignal as typeof AbortSignal).timeout(3500); }",
      errors: [{ messageId: "nameNumericFactor" }],
    },
    { code: "function draw() { globalThis.setTimeout(paint, 3500); }", errors: [{ messageId: "nameNumericFactor" }] },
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
