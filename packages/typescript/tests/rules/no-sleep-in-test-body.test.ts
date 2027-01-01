import rule from "../../src/rules/no-sleep-in-test-body.js";
import { ruleTester, withDefaults } from "./_tester.js";

const RULE_TESTER = ruleTester();

const TEST_FILE = "/repo/src/worker.test.ts";

RULE_TESTER.run("no-sleep-in-test-body", rule, withDefaults({ filename: TEST_FILE }, {
  valid: [
    { code: "test('case',async()=>{await new Promise(resolve=>window.setTimeout(resolve,0));});" },
    { code: "const window = fakeWindow; test('case',async()=>{await new Promise(resolve=>window.setTimeout(resolve,200));});" },
    { code: "const globalThis = fakeWindow; test('case',async()=>{await new Promise(resolve=>globalThis.setTimeout(resolve,200));});" },
    { code: "test('case',async()=>{await new Promise(window=>window.setTimeout(window,200));});" },
    { code: "test('case',async()=>{await new Promise(resolve=>clock.setTimeout(resolve,200));});" },
    { code: "test('case',async()=>{await new Promise(resolve=>{start(resolve); window.setTimeout(resolve,200);});});" },
    { code: "test('case',()=>{window.setTimeout(work,200);});" },
    ...([
      ["fixture value factory is not a test registration", "import {test as base} from 'vitest'; const fixtureTest = base.extend('latencyFake', async () => { await sleep(50); });"],
      ["fixture timing fake remains nested", "import {test as base} from 'vitest'; const fixtureTest = base.extend({port: 3000}); fixtureTest('timeout', async () => { const fake = async () => { await sleep(50); }; await consume(fake); });"],
      ["custom extension keeps its own callback semantics", "const base = custom; const fixtureTest = base.extend({port: 3000}); fixtureTest('custom', async () => { await sleep(50); });"],
      ["fixture-supplied delay helper is a dependency", "import {test as base} from 'vitest'; const fixtureTest = base.extend({wait: custom}); fixtureTest('custom wait', async ({wait}) => { await wait(50); });"],
      ["worker lifecycle hooks are outside per-test policy", "import {test as base} from 'vitest'; const fixtureTest = base.extend({port: 3000}); fixtureTest.beforeAll(async () => { await sleep(50); });"],
      ["mutated fixture API no longer proves hook ownership", "import {test as base} from 'vitest'; const fixtureTest = base.extend({port: 3000}); fixtureTest.beforeEach = custom; fixtureTest.beforeEach(async () => { await sleep(50); });"],
      ["mutated nested fixture API no longer proves callback ownership", "import {test as base} from 'vitest'; const fixtureTest = base.extend({port: 3000}); fixtureTest.only.each = custom; fixtureTest.only.each([1, 2])('custom', async () => { await sleep(50); });"],
    ] as const).map(([name, code]) => ({name, code, filename: TEST_FILE})),
    ...([
      ["zero-delay yield in act", "import {act} from 'react'; it('x', async () => { await act(async () => { await sleep(0); }); });"],
      ["parameterized delay in act", "import {act} from 'react'; it.each([0, 450])('x', async (ms) => { await act(() => sleep(ms)); });"],
      ["act inside a helper", "import {act} from 'react'; async function settle() { await act(() => sleep(50)); } it('x', async () => { await settle(); });"],
      ["act inside a nested fake", "import {act} from 'react'; it('x', async () => { const fake = async () => { await act(() => sleep(50)); }; await use(fake); });"],
      ["act of another module", "import {act} from './harness.js'; it('x', async () => { await act(() => sleep(50)); });"],
      ["act that nothing imports", "it('x', async () => { await act(() => sleep(50)); });"],
      ["act that nothing waits for", "import {act} from 'react'; it('x', async () => { act(async () => { await sleep(50); }); });"],
      ["act whose result is test input", "import {act} from 'react'; it('x', async () => { const late = act(() => sleep(50)); await use(late); });"],
      ["latency fake inside act", "import {act} from 'react'; it('x', async () => { await act(async () => { load(async () => { await sleep(50); }); }); });"],
      ["zero timer promise", "import {setTimeout} from 'node:timers/promises'; it('x', async () => { await setTimeout(0); });"],
      ["timer promise as a race deadline", "import {setTimeout} from 'node:timers/promises'; it('x', async () => { expect(await Promise.race([work(), setTimeout(1000, 'late')])).toBe(1); });"],
      ["other timer promise", "import {setInterval} from 'node:timers/promises'; it('x', async () => { await setInterval(50); });"],
      ["setTimeout of another module", "import {setTimeout} from './clock.js'; it('x', async () => { await setTimeout(50); });"],
    ] as const).map(([name, code]) => ({name, code, filename: TEST_FILE})),
    { name: "keeps a wrapped zero-delay yield", code: 'it("yield", async () => { await sleep((0 as const)); });' },
    { name: "keeps a wrapped dynamic delay opaque", code: 'it("retry", async () => { await sleep((duration as number)); });' },
    { name: "keeps a wrapped delay inside a latency fake", code: 'it("timeout", async () => { const fake = async () => { await sleep((50 as const)); }; await verify(fake); });' },

    { name: "binding ownership: sleep-local-shadow", code: "function test(name:string, callback:()=>unknown) { return callback; }test('case',async()=>{await new Promise(resolve => setTimeout(resolve, 5));});" },
    { name: "binding ownership: sleep-unrelated-import", code: "import {test} from './application.js';test('case',async()=>{await new Promise(resolve => setTimeout(resolve, 5));});" },
    { name: "binding ownership: sleep-imported-describe-alias", code: "import {describe as test} from 'vitest';test('case',async()=>{await new Promise(resolve => setTimeout(resolve, 5));});" },
    { name: "binding ownership: sleep-unknown-method", code: "test.transform('case',async()=>{await new Promise(resolve => setTimeout(resolve, 5));});" },
    { name: "binding ownership: sleep-parameter-delay", code: "test('case',async()=>{await new Promise(resolve=>setTimeout(resolve,delay));});" },
    { name: "binding ownership: sleep-zero-yield", code: "test('case',async()=>{await new Promise(resolve=>setTimeout(resolve,0));});" },
    { name: "binding ownership: sleep-nested-data-callback", code: "test('case',()=>{const fake=async()=>{await new Promise(resolve => setTimeout(resolve, 5));};use(fake);});" },
    { name: "binding ownership: assigned-local", code: "let test=adapter;test('case',async()=>{await new Promise(resolve=>setTimeout(resolve,5))});" },

    { name: "allows zero-delay yielding in an erased test callback", code: "test('flushes', (async () => { await sleep(0); })!);" },
    { name: "retains nested helper exclusion in an erased test callback", code: "test('latency input', (async () => { const delayed = async () => { await sleep(50); }; await consume(delayed); })!);" },
    { code: "test('operation', async () => { await new Promise((resolve, reject) => { start(resolve); setTimeout(reject, 50); }); });" },
    { code: "test('operation', async () => { await new Promise((resolve) => { start(resolve); setTimeout(resolve, 50); }); });" },
    { code: "test('deadline', async () => { await new Promise((resolve, reject) => setTimeout(reject, 50)); });" },
    { code: "test('fixture', async ({wait}) => { await wait(10); });" },
    { code: "test('local helper', async () => { const sleep = verifyEvent; await sleep(10); });" },
    { code: "test('custom constructor', async (Promise) => { await new Promise((resolve) => setTimeout(resolve, 50)); });" },
    { code: "test('custom timer', async (setTimeout) => { await new Promise((resolve) => setTimeout(resolve, 50)); });" },
    { code: "test('resolver named timer', async () => { await new Promise((setTimeout) => setTimeout(setTimeout, 50)); });" },
    { name: "accepts the documented fake timer", filename: "src/retry.test.ts", code: "it('retries', async () => { vi.useFakeTimers(); try { const result = retry(); await vi.advanceTimersByTimeAsync(50); await result; } finally { vi.useRealTimers(); } });" },
    {
      name: "allows a Promise sleep inside a nested latency fake",
      code: [
        "it('times out a slow upstream', async () => {",
        "  const slowFetch = async () => {",
        "    await new Promise((r) => setTimeout(r, 5000));",
        "    return new Response('late');",
        "  };",
        "  await expect(withTimeout(slowFetch, 100)).rejects.toThrow();",
        "});",
      ].join("\n"),
    },
    {
      name: "allows a helper sleep inside a nested latency fake",
      code: [
        "it('cancels in flight work', async () => {",
        "  function hang() { return sleep(1000); }",
        "  await expect(race(hang())).rejects.toThrow();",
        "});",
      ].join("\n"),
    },
    {
      name: "allows a timed Promise used as deferred test input",
      code: "it('renders suspense', async () => { const deferred = new Promise((resolve) => setTimeout(() => resolve('done'), 10)); expect(await render(deferred)).toBe('done'); });",
    },
    {
      name: "allows a helper delay captured as test input",
      code: "it('races work', async () => { const delayed = sleep(10); expect(await race(delayed, work())).toBe('work'); });",
    },
    {
      name: "allows a zero-delay Promise used to flush the event loop",
      code: "it('flushes', async () => { await new Promise((r) => setTimeout(r, 0)); });",
    },
    {
      name: "allows a zero-delay helper used to flush the event loop",
      code: "it('flushes', async () => { await sleep(0); });",
    },
    {
      name: "allows a parameterized helper delay",
      code: "it('waits the configured backoff', async () => { await sleep(config.backoffMs); });",
    },
    {
      name: "allows a parameterized Promise delay",
      code: "it('waits the configured backoff', async () => { await new Promise((r) => setTimeout(r, config.backoffMs)); });",
    },
    {
      name: "allows deterministic fake-timer advancement",
      code: [
        "it('retries after the backoff', async () => {",
        "  vi.useFakeTimers();",
        "  const p = retry(fn);",
        "  await vi.advanceTimersByTimeAsync(5000);",
        "  await p;",
        "});",
      ].join("\n"),
    },
    {
      name: "allows setTimeout when it is not wrapped as a Promise sleep",
      code: "it('debounces', () => { setTimeout(() => fire(), 100); vi.runAllTimers(); });",
    },
    {
      name: "ignores Promise sleeps outside test files",
      filename: "/repo/src/queue-consumer.ts",
      code: "export async function backoff() { await new Promise((r) => setTimeout(r, 250)); }",
    },
    {
      name: "ignores helper sleeps outside a test callback",
      code: "const warmup = async () => { await sleep(50); };",
    },
    {
      name: "ignores helper sleeps reached through a describe-scoped helper",
      code: "describe('suite', () => { const d = () => sleep(10); it('x', () => { d(); }); });",
    },
  ],
  invalid: [
    { code: "test('case',async()=>{await new Promise((resolve)=>{window.setTimeout(resolve,200);});});", errors: [{ messageId: "noSleepInTestBody" }] },
    { code: "test('case',async()=>{await new Promise(resolve=>globalThis.setTimeout(resolve,5));});", errors: [{ messageId: "noSleepInTestBody" }] },
    ...([
      ["fixture test fixed sleep", "import {test as base} from 'vitest'; const fixtureTest = base.extend({port: 3000}); fixtureTest('ready', async () => { await sleep(50); });"],
      ["fixture-aware beforeEach fixed sleep", "import {test as base} from 'vitest'; const fixtureTest = base.extend('port', 3000); fixtureTest.beforeEach(async () => { await sleep(50); });"],
      ["fixture-aware afterEach fixed sleep", "import {test as base} from 'vitest'; const fixtureTest = base.extend('port', 3000); fixtureTest.afterEach(async () => { await new Promise(resolve => setTimeout(resolve, 50)); });"],
      ["fixture for callback fixed sleep", "import {test as base} from 'vitest'; const fixtureTest = base.extend({port: 3000}); fixtureTest.for([1, 2])('ready', async () => { await sleep(50); });"],
      ["fixture for callback with hook lifecycle", "import {test as base} from 'vitest'; const fixtureTest = base.extend({port: 3000}); fixtureTest.beforeEach(() => prepare()); fixtureTest.for([1, 2])('ready', async () => { await sleep(50); });"],
    ] as const).map(([name, code]) => ({name, code, filename: TEST_FILE, errors: [{messageId: "noSleepInTestBody" as const}]})),
    ...([
      ["timer promise", "import {setTimeout} from 'node:timers/promises'; it('x', async () => { await setTimeout(450); });"],
      ["renamed timer promise", "import {setTimeout as rest} from 'timers/promises'; it('x', async () => { await rest(450); });"],
      ["timer promise as the body of act", "import {setTimeout} from 'node:timers/promises'; import {act} from '@testing-library/react'; it('x', async () => { await act(() => setTimeout(450)); });"],
      ["Promise sleep in act", "import {act} from 'react'; it('x', async () => { await act(async () => { late.resolve(); await new Promise((resolve) => { setTimeout(resolve, 20); }); }); });"],
      ["helper sleep in a renamed act", "import {act as settle} from 'react-dom/test-utils'; it('x', async () => { await settle(async () => { await sleep(20); }); });"],
      ["sleep in nested act calls", "import {act} from 'react'; it('x', async () => { await act(async () => { await act(() => sleep(20)); }); });"],
      ["returned act in a hook", "import {act} from 'react'; afterEach(() => act(() => sleep(20)));"],
    ] as const).map(([name, code]) => ({name, code, filename: TEST_FILE, errors: [{messageId: "noSleepInTestBody" as const}]})),
    { name: "retains a fixed delay through a const assertion", code: 'it(("retries" as const), async () => { await sleep((50 as const)); });', errors: [{ messageId: "noSleepInTestBody" }] },
    { name: "retains a fixed Promise timer through a satisfies wrapper", code: 'it("retries", async () => { await new Promise(resolve => setTimeout(resolve, (50 satisfies number))); });', errors: [{ messageId: "noSleepInTestBody" }] },

    { name: "binding ownership: sleep-global", code: "test('case',async()=>{await new Promise(resolve => setTimeout(resolve, 5));});", errors: [{ messageId: "noSleepInTestBody" }] },
    { name: "binding ownership: sleep-named-import", code: "import {test} from 'vitest';test('case',async()=>{await new Promise(resolve => setTimeout(resolve, 5));});", errors: [{ messageId: "noSleepInTestBody" }] },
    { name: "binding ownership: sleep-renamed-import", code: "import {test as check} from 'vitest';check('case',async()=>{await new Promise(resolve => setTimeout(resolve, 5));});", errors: [{ messageId: "noSleepInTestBody" }] },
    { name: "binding ownership: sleep-node-default", code: "import check from 'node:test';check('case',async()=>{await new Promise(resolve => setTimeout(resolve, 5));});", errors: [{ messageId: "noSleepInTestBody" }] },
    { name: "binding ownership: renamed-before-each", code: "import {beforeEach as prepare} from 'vitest';prepare(async()=>{await new Promise(resolve=>setTimeout(resolve,5))});", errors: [{ messageId: "noSleepInTestBody" }] },

    { name: "reports the documented fixed sleep", filename: "src/retry.test.ts", code: "it('retries', async () => { await sleep(50); expect(done()).toBe(true); });", errors: [{ messageId: "noSleepInTestBody" }] },
    {
      name: "reports an expression-bodied Promise sleep in an it callback",
      code: "it('eventually posts', async () => { await new Promise((r) => setTimeout(r, 50)); expect(posted()).toBe(true); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports a block-bodied Promise sleep in a test callback",
      code: "test('eventually posts', async () => { await new Promise((r) => { setTimeout(r, 100); }); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports a sleep helper with a fixed delay",
      code: "it('eventually posts', async () => { await sleep(200); expect(posted()).toBe(true); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports a delay helper in an it.only callback",
      code: "it.only('eventually posts', async () => { await delay(10); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports a sleep helper in an it.each callback",
      code: "it.each([1, 2])('case %i', async () => { await sleep(5); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports a Promise sleep in a beforeEach hook",
      code: "beforeEach(async () => { await new Promise((r) => setTimeout(r, 25)); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports a helper sleep in a tests directory",
      filename: "/repo/tests/router.ts",
      code: "it('settles', async () => { await sleep(30); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports a helper sleep in a spec.tsx file",
      filename: "/repo/src/router.spec.tsx",
      code: "it('settles', async () => { await sleep(30); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports wait and pause helpers with fixed delays",
      code: "test('settles', async () => { await wait(10); await pause(20); });",
      errors: [
        { messageId: "noSleepInTestBody" },
        { messageId: "noSleepInTestBody" },
      ],
    },
    {
      name: "reports a Promise sleep with a function executor",
      code: "test('settles', async () => { await new Promise(function (resolve) { setTimeout(resolve, 10); }); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports a Promise sleep returned directly by a test",
      code: "test('settles', () => new Promise((resolve) => setTimeout(resolve, 10)));",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports a helper sleep in a test.skip callback",
      code: "test.skip('settles', async () => { await sleep(10); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports a helper sleep in a tagged test.each callback",
      code: "test.each`value\n${1}`('case', async () => { await sleep(10); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports a helper sleep in an afterEach hook",
      code: "afterEach(async () => { await sleep(10); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
    {
      name: "reports a helper sleep in a traditional function test callback",
      code: "test('settles', async function () { await sleep(10); });",
      errors: [{ messageId: "noSleepInTestBody" }],
    },
  ],
}));
