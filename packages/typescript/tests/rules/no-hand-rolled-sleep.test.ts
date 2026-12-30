// vitest: shared-module-graph
import rule from "../../src/rules/no-hand-rolled-sleep.js";
import { ruleTester, withDefaults } from "./_tester.js";

const RULE_TESTER = ruleTester();

const SERVER = "/repo/src/lib/queue.ts";

RULE_TESTER.run("no-hand-rolled-sleep", rule, withDefaults({ filename: SERVER }, {
  valid: [
    {
      name: "retains the fallback and clears the timer on both outcomes",
      code: `let timer: ReturnType<typeof setTimeout> | undefined;
             try {
               await Promise.race([work, new Promise(r => { timer = setTimeout(r, ms, false); })]);
             } finally {
               clearTimeout(timer);
             }`,
    },
    { name: "allows a zero-delay fallback", code: "Promise.race([work, new Promise(r => setTimeout(r, 0, []))]);" },
    { name: "allows a lone delay", code: "Promise.race([new Promise(r => setTimeout(r, ms, false))]);" },
    { name: "ignores other combinators", code: "Promise.all([work, new Promise(r => setTimeout(r, ms, false))]);" },
    { name: "ignores custom races", code: "scheduler.race([work, new Promise(r => setTimeout(r, ms, false))]);" },
    { name: "ignores a secondary argument", code: "Promise.race([work], [other, new Promise(r => setTimeout(r, ms, false))]);" },
    { name: "ignores nested values", code: "Promise.race([work, wrap(new Promise(r => setTimeout(r, ms, false)))]);" },
    { name: "preserves injected timers in races", code: "function wait(setTimeout) { return Promise.race([work, new Promise(r => setTimeout(r, ms, false))]); }" },
    { name: "resolves the actual executor parameter", code: "Promise.race([work, new Promise(r => setTimeout(() => other(false), ms))]);" },
    { name: "preserves callback side effects", code: "Promise.race([work, new Promise(r => setTimeout(() => { log(); r(false); }, ms))]);" },
    { name: "preserves a lazy fallback call", code: "Promise.race([work, new Promise(r => setTimeout(() => r(load()), ms))]);" },
    { name: "preserves a possible lazy getter", code: "Promise.race([work, new Promise(r => setTimeout(() => r(state.value), ms))]);" },
    { name: "excludes nonprimitive regex literals", code: "Promise.race([work, new Promise(r => setTimeout(r, ms, /fallback/))]);" },
    {
      name: "preserves a lazy thenable spread with the delay in a client timer",
      code: `"use client";
             function load(cache: Promise<boolean>, refresh: PromiseLike<boolean>, ms: number) {
               const args = [ms, refresh] as const;
               return Promise.race([cache, new Promise<boolean>(r => window.setTimeout(r, ...args))]);
             }`,
    },
    {
      name: "preserves a lazy thenable passed through the timer",
      code: `function load(refresh: PromiseLike<string>) {
               return Promise.race([cache, new Promise(r => setTimeout(r, ms, refresh))]);
             }`,
    },
    {
      name: "preserves a lazy thenable adopted by the callback",
      code: `function load(refresh: PromiseLike<string>) {
               return Promise.race([cache, new Promise(r => setTimeout(() => r(refresh), ms))]);
             }`,
    },
    {
      name: "preserves a shadowed undefined that can be a thenable",
      code: "function load(undefined) { return Promise.race([cache, new Promise(r => setTimeout(r, ms, undefined))]); }",
    },
    {
      name: "checks Promise binding at the race as well as at construction",
      code: `const timeout = new Promise(r => setTimeout(r, ms, false));
             function run(Promise) { return Promise.race([work, timeout]); }
             run(other);`,
    },
    {
      name: "ignores a different binding named timeout",
      code: `const timeout = new Promise(r => setTimeout(r, ms, false));
             function run(timeout) { return Promise.race([work, timeout]); }
             run(other);`,
    },
    {
      name: "preserves shared deadlines",
      code: `const timeout = new Promise(r => setTimeout(r, ms, false));
             await Promise.race([work, timeout]);
             await timeout;`,
    },
    {
      name: "preserves exported deadlines",
      code: `export const timeout = new Promise(r => setTimeout(r, ms, false));
             await Promise.race([work, timeout]);`,
    },
    {
      name: "preserves deadlines exported separately",
      code: `const timeout = new Promise(r => setTimeout(r, ms, false));
             export { timeout as deadline };
             await Promise.race([work, timeout]);`,
    },
    {
      name: "preserves deadlines captured by a separately exported function",
      code: `const timeout = new Promise(r => setTimeout(r, ms, false));
             function run(task) { return Promise.race([task, timeout]); }
             export { run as beforeDeadline };
             await run(work);`,
    },
    {
      name: "skips mutable timers",
      code: `let timeout = new Promise(r => setTimeout(r, ms, false));
             await Promise.race([work, timeout]);`,
    },
    {
      name: "preserves deadlines across turns",
      code: `const timeout = new Promise(r => setTimeout(r, ms, false));
             for (const task of tasks) await Promise.race([task, timeout]);`,
    },
    {
      name: "preserves deadlines in a reused closure",
      code: `const timeout = new Promise(r => setTimeout(r, ms, false));
             function run(task) { return Promise.race([task, timeout]); }
             run(first); run(second);`,
    },
    {
      name: "preserves deadlines in an escaping closure",
      code: `const timeout = new Promise(r => setTimeout(r, ms, false));
             function run(task) { return Promise.race([task, timeout]); }
             tasks.map(run);`,
    },
    {
      name: "preserves deadlines when a single call site runs repeatedly",
      code: `const timeout = new Promise(r => setTimeout(r, ms, false));
             function run(task) { return Promise.race([task, timeout]); }
             for (const task of tasks) await run(task);`,
    },
    { name: "preserves injected timer semantics", code: "function wait(setTimeout) { return new Promise(resolve => setTimeout(resolve, 100)); }" },
    { name: "preserves injected Promise constructor", code: "function wait(Promise) { return new Promise(resolve => setTimeout(resolve, 100)); }" },
    { name: "preserves shadowed global receiver", code: "function wait(globalThis) { return new Promise(resolve => globalThis.setTimeout(resolve, 100)); }" },
    { name: "preserves timer fulfillment value", code: "new Promise(resolve => setTimeout(resolve, 100, 42));" },
    { name: "does not confuse nested callback parameter with resolve", code: "new Promise(resolve => setTimeout(resolve => resolve(), 100));" },
    {
      name: "accepts the cancellable Node timer",
      code: "import { setTimeout as sleep } from \"node:timers/promises\";\nawait sleep(500, undefined, { signal });",
    },
    {
      name: "accepts AbortSignal.timeout",
      code: `const signal = AbortSignal.timeout(5000);
             await work({ signal });`,
    },
    {
      name: "accepts a concise macrotask yield",
      code: "await new Promise((resolve) => setTimeout(resolve, 0));",
    },
    {
      name: "accepts a block-bodied macrotask yield",
      code: "await new Promise((resolve) => { setTimeout(resolve, 0); });",
    },
    {
      name: "accepts a delayed fallback value",
      code: "await new Promise((resolve) => setTimeout(() => resolve(fallback), 4000));",
    },
    {
      name: "accepts a block-bodied delayed fallback value",
      code: "await new Promise((resolve) => setTimeout(() => { resolve(fallback); }, 4000));",
    },
    {
      name: "accepts a timer cleared on abort",
      code: `await new Promise((resolve) => {
               const timer = setTimeout(resolve, ms);
               signal.addEventListener("abort", () => { clearTimeout(timer); });
             });`,
    },
    {
      name: "accepts an executor that captures its timer",
      code: "await new Promise((resolve) => { timeoutId = setTimeout(resolve, ms); });",
    },
    {
      name: "accepts a rejection executor that captures its timer",
      code: `await new Promise((resolve, reject) => {
               timer = setTimeout(() => reject(new Error("timeout")), ms);
             });`,
    },
    {
      name: "accepts a delayed rejection outside a race",
      code: `const bomb = new Promise((_, reject) => setTimeout(() => reject(new Error("x")), 1000));`,
    },
    {
      name: "accepts a delayed rejection in Promise.all",
      code: `await Promise.all([work, new Promise((_, reject) => setTimeout(reject, 1000))]);`,
    },
    {
      name: "accepts a race arm that captures its timer",
      code: `await Promise.race([
               work,
               new Promise((_, reject) => { timer = setTimeout(() => reject(new Error("x")), ms); }),
             ]);`,
    },
    {
      name: "ignores delayed rejection nested below a race arm",
      code: `await Promise.race([
               work,
               wrap(new Promise((_, reject) => setTimeout(reject, ms))),
             ]);`,
    },
    {
      name: "ignores non-Promise constructors",
      code: "await new Deferred((resolve) => setTimeout(resolve, ms));",
    },
    {
      name: "ignores a timer without a delay",
      code: "await new Promise((resolve) => setTimeout(resolve));",
    },
    {
      name: "ignores a timer with an unrelated callback",
      code: "await new Promise((resolve) => setTimeout(otherCallback, ms));",
    },
    {
      name: "ignores a destructured executor parameter",
      code: "await new Promise(({ resolve }) => setTimeout(resolve, ms));",
    },
    {
      name: "ignores setInterval",
      code: "await new Promise((resolve) => setInterval(resolve, ms));",
    },
    {
      name: "ignores scheduler abstractions",
      code: "await new Promise((resolve) => scheduler.setTimeout(resolve, ms));",
    },
    {
      name: "leaves colocated tests to no-sleep-in-test-body",
      code: "await new Promise((resolve) => setTimeout(resolve, 50));",
      filename: "/repo/src/lib/queue.test.ts",
    },
    {
      name: "leaves test directories to no-sleep-in-test-body",
      code: "await new Promise((resolve) => setTimeout(resolve, 50));",
      filename: "/repo/tests/queue.ts",
    },
    {
      name: "ignores scripts directories",
      code: "await new Promise((resolve) => setTimeout(resolve, 50));",
      filename: "/repo/scripts/backfill.ts",
    },
    {
      name: "ignores root scripts",
      code: "await new Promise((resolve) => setTimeout(resolve, 50));",
      filename: "/repo/audit.mjs",
    },
    {
      name: "ignores generated file paths",
      code: "await new Promise((resolve) => setTimeout(resolve, 50));",
      filename: "/repo/src/api/generated/core/serverSentEvents.gen.ts",
    },
    {
      name: "ignores generated file markers",
      code: `/* @generated - do not edit */
             await new Promise((resolve) => setTimeout(resolve, 50));`,
      filename: "/repo/src/api/client.ts",
    },
    {
      name: "ignores JSX modules by default",
      code: "await new Promise((resolve) => setTimeout(resolve, 400));",
      filename: "/repo/src/components/AgentPanel.tsx",
    },
    {
      name: "ignores use-client modules by default",
      code: `"use client";
             await new Promise((resolve) => setTimeout(resolve, 400));`,
    },
    {
      name: "ignores React modules by default",
      code: `import { useState } from "react";
             await new Promise((resolve) => setTimeout(resolve, 400));`,
    },
    {
      name: "ignores Next client modules by default",
      code: `import { useRouter } from "next/navigation";
             await new Promise((resolve) => setTimeout(resolve, 400));`,
    },
    {
      name: "honors an allowIn glob",
      code: "export const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));",
      filename: "/repo/src/lib/sleep.ts",
      options: [{ allowIn: ["**/lib/sleep.ts"] }],
    },
    {
      name: "ignores a named sleep in a polling loop",
      code: "while (!done) { await sleep(50); }",
    },
    {"name": "ignores scripts with only a type import", "code": "import type { Stats } from \"node:fs\";\nawait new Promise((resolve) => setTimeout(resolve, 60));", "filename": "/repo/scripts/seed.ts"},
    {"name": "ignores Bun scripts", "code": "#!/usr/bin/env bun\nawait new Promise((resolve) => setTimeout(resolve, 70));", "filename": "/repo/scripts/seed.mjs"},
    {"name": "ignores Deno scripts", "code": "#!/usr/bin/env deno\nawait new Promise((resolve) => setTimeout(resolve, 70));", "filename": "/repo/scripts/poll.mts"},
    {"name": "preserves zero-delay yields in Node scripts", "code": "import process from \"node:process\";\nawait new Promise(resolve => setTimeout(resolve, 0));", "filename": "/repo/scripts/poll.mts"},
    {"name": "preserves timer fulfillment values in Node scripts", "code": "import process from \"node:process\";\nawait new Promise(resolve => setTimeout(resolve, 100, 42));", "filename": "/repo/scripts/poll.mts"},
    {"name": "preserves injected timers in Node scripts", "code": "import process from \"node:process\";\nfunction wait(setTimeout) { return new Promise(resolve => setTimeout(resolve, 100)); }", "filename": "/repo/scripts/poll.mts"},
    {"name": "preserves shadowed timers in Node scripts", "code": "import process from \"node:process\";\nconst setTimeout = timer; await new Promise(resolve => setTimeout(resolve, 100));", "filename": "/repo/scripts/poll.mts"},
    {"name": "ignores Node script tests", "code": "import process from \"node:process\";\nawait new Promise(resolve => setTimeout(resolve, 100));", "filename": "/repo/scripts/poll.test.mts"},
    {"name": "ignores generated Node script paths", "code": "import process from \"node:process\";\nawait new Promise(resolve => setTimeout(resolve, 100));", "filename": "/repo/scripts/generated/poll.mts"},
    {"name": "ignores generated Node script markers", "code": "/* @generated */\nimport process from \"node:process\";\nawait new Promise(resolve => setTimeout(resolve, 100));", "filename": "/repo/scripts/poll.mts"},
    {"name": "honors allowIn for Node scripts", "code": "import process from \"node:process\";\nawait new Promise(resolve => setTimeout(resolve, 100));", "filename": "/repo/scripts/poll.mts", "options": [{"allowIn": ["**/scripts/poll.mts"]}]},
    {"name": "ignores Node scripts with client directives", "code": "\"use client\";\nimport process from \"node:process\";\nawait new Promise(resolve => setTimeout(resolve, 100));", "filename": "/repo/scripts/poll.mts"},
  ],

  invalid: [
    {
      name: "reports a timer passing a tuple fallback to the resolver",
      code: `await Promise.race([
               Promise.allSettled([work()]),
               new Promise<[]>((resolve) => { setTimeout(resolve, ms, []); }),
             ]);`,
      errors: [{ messageId: "unclearedRaceTimer" }],
    },
    {
      name: "reports a browser delay in a race even with ordinary sleeps disabled",
      code: "await Promise.race([ready, new Promise<void>(resolve => setTimeout(resolve, ms))]);",
      filename: "/repo/src/components/Boundary.tsx",
      errors: [{ messageId: "unclearedRaceTimer" }],
    },
    {
      name: "reports a deadline used by one local closure",
      code: `"use client";
             function wait(work) {
               const timeout = new Promise<void>(r => { window.setTimeout(r, ms); });
               async function finish() { await Promise.race([work, timeout]); }
               finish().catch(recover);
             }`,
      errors: [{ messageId: "unclearedRaceTimer" }],
    },
    {
      name: "reports a literal fallback in a callback",
      code: "Promise.race([new Promise(resolve => setTimeout(() => resolve(false), ms)), work]);",
      errors: [{ messageId: "unclearedRaceTimer" }],
    },
    {
      name: "sees through erased wrappers around a single-use const and its race",
      code: `const timeout = new Promise(r => setTimeout(() => { r(undefined); }, ms)) as Promise<void>;
             await Promise["race"]([operation, timeout!] as const);`,
      errors: [{ messageId: "unclearedRaceTimer" }],
    },
    {
      name: "retains a single existing Node diagnostic for a no-value sleep in a race",
      code: "await Promise.race([work, new Promise(r => setTimeout(r, ms))]);",
      errors: [{ messageId: "handRolledSleep" }],
    },
    {
      name: "reports a typed block-bodied sleep",
      code: `export const defaultSleep: Sleep = async (milliseconds) => {
               await new Promise<void>((resolve) => { setTimeout(resolve, milliseconds); });
             };`,
      errors: [{ messageId: "handRolledSleep" }],
    },
    {
      name: "reports a concise sleep",
      code: "await new Promise((resolve) => setTimeout(resolve, 500));",
      errors: [{ messageId: "handRolledSleep" }],
    },
    {
      name: "reports a returned sleep helper",
      code: "function sleep(ms: number): Promise<void> { return new Promise((resolve) => setTimeout(resolve, ms)); }",
      errors: [{ messageId: "handRolledSleep" }],
    },
    {
      name: "reports a function-expression executor",
      code: "await new Promise(function (resolve) { setTimeout(resolve, 250); });",
      errors: [{ messageId: "handRolledSleep" }],
    },
    {
      name: "reports an abbreviated resolve parameter",
      code: "await new Promise((r) => setTimeout(r, retryAfterMs));",
      errors: [{ messageId: "handRolledSleep" }],
    },
    {
      name: "reports a concise zero-argument forwarder",
      code: "await new Promise((resolve) => setTimeout(() => resolve(), 750));",
      errors: [{ messageId: "handRolledSleep" }],
    },
    {
      name: "reports a block-bodied zero-argument forwarder",
      code: "await new Promise((resolve) => setTimeout(() => { resolve(); }, 750));",
      errors: [{ messageId: "handRolledSleep" }],
    },
    {
      name: "reports an explicit global timer",
      code: "await new Promise((resolve) => globalThis.setTimeout(resolve, 300));",
      errors: [{ messageId: "handRolledSleep" }],
    },
    {
      name: "reports a computed delay",
      code: "await new Promise((resolve) => setTimeout(resolve, 2 ** attempt * baseMs));",
      errors: [{ messageId: "handRolledSleep" }],
    },
    {
      name: "reports JSX modules when opted in",
      code: "await new Promise((resolve) => setTimeout(resolve, 400));",
      filename: "/repo/src/components/AgentPanel.tsx",
      options: [{ checkClientModules: true }],
      errors: [{ messageId: "handRolledSleep" }],
    },
    {
      name: "reports use-client modules when opted in",
      code: `"use client";
             await new Promise((resolve) => setTimeout(resolve, 400));`,
      options: [{ checkClientModules: true }],
      errors: [{ messageId: "handRolledSleep" }],
    },
    {
      name: "reports a concise Promise.race timeout arm",
      code: `await Promise.race([
               work(),
               new Promise<never>((_, reject) => setTimeout(() => reject(new Error("timed out")), 15000)),
             ]);`,
      errors: [{ messageId: "handRolledTimeoutRace" }],
    },
    {
      name: "reports a block-bodied Promise.race timeout arm",
      code: `return Promise.race([
               operation,
               new Promise<T>((_, reject) => {
                 setTimeout(() => { reject(new CacheError("timeout")); }, timeoutMs);
               }),
             ]);`,
      errors: [{ messageId: "handRolledTimeoutRace" }],
    },
    {
      name: "reports reject passed directly in Promise.race",
      code: "await Promise.race([work(), new Promise((_, reject) => setTimeout(reject, 1000))]);",
      errors: [{ messageId: "handRolledTimeoutRace" }],
    },
    {
      name: "reports reject passed directly in Promise.any",
      code: "await Promise.any([work(), new Promise((_, reject) => setTimeout(reject, 1000))]);",
      errors: [{ messageId: "handRolledTimeoutRace" }],
    },
    {
      name: "reports race timeout arms in client modules",
      code: "await Promise.race([work(), new Promise((_, reject) => setTimeout(reject, 1000))]);",
      filename: "/repo/src/components/Panel.tsx",
      errors: [{ messageId: "handRolledTimeoutRace" }],
    },
    {"name": "reports a typed sleep in a Node-importing script", "code": "import process from \"node:process\";\nconst pause = (delay: number) => new Promise<void>((resolve) => { setTimeout(resolve, delay); });\nprocess.exitCode = 0;", "filename": "/repo/.github/scripts/poll-status.mts", "errors": [{"messageId": "handRolledSleep"}]},
    {"name": "reports a sleep in a Node-shebang script", "code": "#!/usr/bin/env node\nawait new Promise((resolve) => setTimeout(resolve, 400));", "filename": "/repo/scripts/render.mjs", "errors": [{"messageId": "handRolledSleep"}]},
  ],
}));
