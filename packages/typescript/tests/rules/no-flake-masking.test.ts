import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-flake-masking.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const TEST_FILE = "/repo/src/sync.test.ts";
const SOURCE_FILE = "/repo/src/sync.ts";
const CONFIG_FILE = "/repo/vitest.config.ts";
const PLAYWRIGHT_CONFIG = "/repo/tests/e2e/playwright.config.ts";
const PLAYWRIGHT_TEST = "/repo/tests/e2e/login.spec.ts";

const valid = (name: string, code: string, filename = TEST_FILE) => ({ name, code, filename });
const invalid = (name: string, code: string, messageId: "retry" | "timeout", filename = TEST_FILE, count = 1) => ({
  name, code, filename, errors: Array.from({ length: count }, () => ({ messageId })),
});
const restoreDefault = (name: string, code: string, output: string) => ({
  name, code, filename: TEST_FILE, output: null,
  errors: [{ messageId: "timeout", suggestions: [{ messageId: "restoreDefaultTimeout", output }] }],
});
const reportOnlyTimeout = (name: string, code: string) => ({
  name, code, filename: TEST_FILE, errors: [{ messageId: "timeout", suggestions: [] }],
});

ruleTester().run("no-flake-masking", rule, {
  valid: [
    valid("plain test", "import { it } from 'vitest'; it('syncs', async () => { await sync(); });"),
    valid("zero retry", "import { it } from 'vitest'; it('syncs', { retry: 0 }, async () => {});"),
    valid("zero retry object", "import { it } from 'vitest'; it('syncs', { retry: { count: 0 } }, async () => {});"),
    valid("default zero retry object", "import { it } from 'vitest'; it('syncs', { retry: {} }, async () => {});"),
    valid("closed empty retry spread", "import { it } from 'vitest'; it('syncs', { retry: { ...{} } }, async () => {});"),
    valid("closed zero retry spread", "import { it } from 'vitest'; it('syncs', { retry: { ...{ count: 0 } } }, async () => {});"),
    valid("closed spread overrides a positive count", "import { it } from 'vitest'; it('syncs', { retry: { count: 2, ...{ count: 0 } } }, async () => {});"),
    valid("unrelated spread preserves an own zero count", "import { it } from 'vitest'; it('syncs', { retry: { count: 0, ...{ delay: 1 } } }, async () => {});"),
    valid("spread does not copy an inherited retry count", "import { it } from 'vitest'; it('syncs', { retry: { ...{ __proto__: { count: 2 } } } }, async () => {});"),
    valid("null prototype has no inherited retry count", "import { it } from 'vitest'; it('syncs', { retry: { __proto__: null } }, async () => {});"),
    valid("known inherited zero retry count", "import { it } from 'vitest'; it('syncs', { retry: { __proto__: { count: 0 } } }, async () => {});"),
    valid("a prototype-named method is an own ordinary property", "import { it } from 'vitest'; it('syncs', { retry: { __proto__() {} } }, async () => {});"),
    valid("undefined retry count uses the default", "import { it } from 'vitest'; it('syncs', { retry: { count: undefined } }, async () => {});"),
    valid("null retry count uses the runtime default", "import { it } from 'vitest'; it('syncs', { retry: { count: null } }, async () => {});"),
    valid("setter-only count reads as undefined", "import { it } from 'vitest'; it('syncs', { retry: { set count(value) {} } }, async () => {});"),
    valid("zero data replaces a count accessor pair", "import { it } from 'vitest'; it('syncs', { retry: { get count() { return 2; }, set count(value) {}, count: 0 } }, async () => {});"),
    valid("a setter after data does not recover an earlier getter", "import { it } from 'vitest'; it('syncs', { retry: { get count() { return 2; }, count: 2, set count(value) {} } }, async () => {});"),
    valid("a spread copies a setter-only count as undefined data", "import { it } from 'vitest'; it('syncs', { retry: { get count() { return 2; }, ...{ set count(value) {} } } }, async () => {});"),
    valid("void count uses the default", "import { it } from 'vitest'; it('syncs', { retry: { count: void 0 } }, async () => {});"),
    valid("retry delay does not enable a default count", "import { it } from 'vitest'; it('syncs', { retry: { delay: 100 } }, async () => {});"),
    valid("explicit zero overrides an earlier spread", "import { it } from 'vitest'; it('syncs', { retry: { ...options, count: 0 } }, async () => {});"),
    valid("zero count uses an unchanged scalar constant", "import { it } from 'vitest'; const COUNT = 0; it('syncs', { retry: { count: COUNT } }, async () => {});"),
    valid("own zero count overrides inherited retry count", "import { it } from 'vitest'; it('syncs', { retry: { __proto__: { count: 2 }, count: 0 } }, async () => {});"),
    valid("vi zero retry object", "import { vi } from 'vitest'; vi.setConfig({ retry: { count: 0 } });"),
    valid("vitest zero retry object config", "import { defineConfig } from 'vitest/config'; export default defineConfig({ test: { retry: { count: 0 } } });", CONFIG_FILE),
    valid("false retry const", "import { it } from 'vitest'; const RETRY = 0; it('syncs', { retry: RETRY }, async () => {});"),
    valid("default timeout", "import { it } from 'vitest'; it('syncs', async () => {}, 5000);"),
    valid("node:test default import has no default timeout", "import test from 'node:test'; test('syncs', { timeout: 30_000 }, async () => {});"),
    valid("node:test named imports have no default timeout", "import { describe, it } from 'node:test'; describe('sync', { timeout: 60_000 }, () => { it('syncs', { timeout: 30_000 }, async () => {}); });"),
    valid("below unit timeout boundary", "import { it } from 'vitest'; it('syncs', async () => {}, 4999);"),
    valid("below playwright timeout boundary", "import { test } from '@playwright/test'; test.setTimeout(29_999);", PLAYWRIGHT_TEST),
    valid("lowered timeout option", "import { it } from 'vitest'; it('syncs', { timeout: 200 }, async () => {});"),
    valid("unresolved timeout stays opaque", "import { it } from 'vitest'; it('syncs', async () => {}, budget());"),
    valid("hook timeout is outside per-test policy", "import { beforeAll } from 'vitest'; beforeAll(async () => { await boot(); }, 60_000);"),
    valid("local test helper", "function it(name: string, fn: () => void, timeout: number) { return [name, fn, timeout]; } it('x', () => {}, 60_000);"),
    valid("unrelated test import", "import { it } from './harness.js'; it('x', () => {}, 60_000);"),
    valid("unrelated test with a named callback", "import { it } from './harness.js'; it('x', check, 60_000);"),
    valid("named callback at the default budget", "import { test } from 'vitest'; function check() {} test('syncs', check, 5000);"),
    valid("named options are not a callback", "import { test } from 'vitest'; const options = { retry: 0 }; test('syncs', options, 30_000);"),
    valid("reassigned callback has unknown provenance", "import { test } from 'vitest'; let check = () => {}; check = options; test('syncs', check, 30_000);"),
    valid("no override remains after removing the options object", "import { it } from 'vitest'; it('syncs', async () => {});"),
    valid("non-test file test call", "it('x', () => {}, 60_000);", SOURCE_FILE),
    valid("playwright test details are not unit options", "import { test } from '@playwright/test'; test('logs in', { tag: '@smoke' }, async () => {});", PLAYWRIGHT_TEST),
    valid("playwright default timeout", "import { test } from '@playwright/test'; test.setTimeout(30_000);", PLAYWRIGHT_TEST),
    valid("vitest config without retry", "import { defineConfig } from 'vitest/config'; export default defineConfig({ test: { testTimeout: 20_000 } });", CONFIG_FILE),
    valid("unrelated defineConfig", "import { defineConfig } from 'vite'; export default defineConfig({ test: { retry: 2 } });", CONFIG_FILE),
    valid("playwright zero retries", "import { defineConfig } from '@playwright/test'; export default defineConfig({ retries: 0, timeout: 90_000 });", PLAYWRIGHT_CONFIG),
    valid("vi.setConfig lowered timeout", "import { vi } from 'vitest'; vi.setConfig({ testTimeout: 1000 });"),
    valid("local vi object", "const vi = { setConfig(options: object) { return options; } }; vi.setConfig({ testTimeout: 60_000 });"),
  ],
  invalid: [
    invalid("retry option", "import { it } from 'vitest'; it('syncs', { retry: 2 }, async () => {});", "retry"),
    invalid("retry object count", "import { it } from 'vitest'; it('syncs', { retry: { count: 2 } }, async () => {});", "retry"),
    invalid("closed spread retains a positive retry count", "import { it } from 'vitest'; it('syncs', { retry: { ...{ count: 2 } } }, async () => {});", "retry"),
    invalid("nested closed spread retains a positive retry count", "import { it } from 'vitest'; it('syncs', { retry: { ...{ ...{ count: 2 } } } }, async () => {});", "retry"),
    invalid("shadowed undefined is an unknown retry count", "import { it } from 'vitest'; function register(undefined) { it('syncs', { retry: { count: undefined } }, async () => {}); }", "retry"),
    invalid("a later spread can override zero", "import { it } from 'vitest'; it('syncs', { retry: { count: 0, ...options } }, async () => {});", "retry"),
    invalid("an accessor count stays opaque", "import { it } from 'vitest'; it('syncs', { retry: { get count() { return attempts(); } } }, async () => {});", "retry"),
    invalid("a later setter preserves a count getter", "import { it } from 'vitest'; it('syncs', { retry: { get count() { return 2; }, set count(value) {} } }, async () => {});", "retry"),
    invalid("a getter after a setter enables the count", "import { it } from 'vitest'; it('syncs', { retry: { set count(value) {}, get count() { return 2; } } }, async () => {});", "retry"),
    invalid("a spread reads a preserved getter from its accessor pair", "import { it } from 'vitest'; it('syncs', { retry: { ...{ get count() { return 2; }, set count(value) {} } } }, async () => {});", "retry"),
    invalid("inherited count stays opaque", "import { it } from 'vitest'; it('syncs', { retry: { __proto__: { count: 2 } } }, async () => {});", "retry"),
    invalid("jest retryTimes keeps its numeric contract", "import { jest } from '@jest/globals'; jest.retryTimes({ count: 0 });", "retry"),
    invalid("playwright retries keep their numeric contract", "import { defineConfig } from '@playwright/test'; export default defineConfig({ retries: { count: 0 } });", "retry", PLAYWRIGHT_CONFIG),
    invalid("CI-conditional retry", "import { it } from 'vitest'; it('syncs', { retry: process.env.CI ? 2 : 0 }, async () => {});", "retry"),
    { name: "trailing retry and timeout options", filename: TEST_FILE, code: "import { test } from 'vitest'; test('syncs', async () => {}, { retry: 1, timeout: 20_000 });", errors: [{ messageId: "retry" }, { messageId: "timeout" }] },
    invalid("suite retry", "import { describe } from 'vitest'; describe('sync', { retry: 3 }, () => {});", "retry"),
    restoreDefault("raised trailing timeout", "import { it } from 'vitest'; it('syncs', async () => {}, 30_000);",
      "import { it } from 'vitest'; it('syncs', async () => {});"),
    restoreDefault("raised budget with a named callback and an aliased import",
      "import { test as check } from 'vitest'; function sync() {} check('syncs', sync, 30_000);",
      "import { test as check } from 'vitest'; function sync() {} check('syncs', sync);"),
    restoreDefault("raised budget with a constant arrow callback",
      "import { test } from 'vitest'; const sync = () => {}; test('syncs', sync, 30_000);",
      "import { test } from 'vitest'; const sync = () => {}; test('syncs', sync);"),
    invalid("first raised unit timeout", "import { it } from 'vitest'; it('syncs', async () => {}, 5001);", "timeout"),
    invalid("vitest timeout beside a node:test import", "import test from 'node:test'; import { it } from 'vitest'; it('syncs', { timeout: 30_000 }, async () => {});", "timeout"),
    invalid("first raised playwright timeout", "import { test } from '@playwright/test'; test.setTimeout(30_001);", "timeout", PLAYWRIGHT_TEST),
    reportOnlyTimeout("raised timeout through const", "import { it } from 'vitest'; const SLOW = 15_000; it('syncs', async () => {}, SLOW);"),
    restoreDefault("raised timeout option", "import { it } from 'vitest'; it('syncs', { timeout: 30_000 }, async () => {});",
      "import { it } from 'vitest'; it('syncs', async () => {});"),
    restoreDefault("trailing options with a trailing comma", "import { it } from 'vitest'; it('syncs', async () => {}, { timeout: 30_000 },);",
      "import { it } from 'vitest'; it('syncs', async () => {},);"),
    reportOnlyTimeout("another option must be preserved", "import { it } from 'vitest'; it('syncs', { timeout: 30_000, retry: 0 }, async () => {});"),
    reportOnlyTimeout("a comment inside the options is preserved", "import { it } from 'vitest'; it('syncs', { /* manual review */ timeout: 30_000 }, async () => {});"),
    reportOnlyTimeout("a comment before the timeout is preserved", "import { it } from 'vitest'; it('syncs', async () => {}, /* manual review */ 30_000);"),
    invalid("global test with modifier", "it.concurrent('syncs', async () => {}, 10_000);", "timeout"),
    invalid("each table", "import { it } from 'vitest'; it.each([1, 2])('syncs %i', async () => {}, 10_000);", "timeout"),
    invalid("vitest fixture test", "import { test as base } from 'vitest'; const test = base.extend({ port: 3000 }); test('syncs', async () => {}, 10_000);", "timeout"),
    invalid("vi.setConfig retry", "import { vi } from 'vitest'; vi.setConfig({ retry: 1 });", "retry"),
    invalid("vi.setConfig hook timeout", "vi.setConfig({ hookTimeout: 30_000 });", "timeout"),
    invalid("jest retryTimes", "import { jest } from '@jest/globals'; jest.retryTimes(3);", "retry"),
    invalid("jest setTimeout", "jest.setTimeout(20_000);", "timeout"),
    invalid("playwright setTimeout", "import { test } from '@playwright/test'; test.setTimeout(120_000);", "timeout", PLAYWRIGHT_TEST),
    invalid("playwright describe retries", "import { test } from '@playwright/test'; test.describe.configure({ retries: 2 });", "retry", PLAYWRIGHT_TEST),
    invalid("vitest config retry", "import { defineConfig } from 'vitest/config'; export default defineConfig({ test: { retry: 2 } });", "retry", CONFIG_FILE),
    invalid("vitest nested project retry", "import { defineConfig } from 'vitest/config'; export default defineConfig({ test: { projects: [{ test: { name: 'node', retry: 1 } }] } });", "retry", CONFIG_FILE),
    invalid("playwright config retries", "import { defineConfig } from '@playwright/test'; export default defineConfig({ retries: process.env.CI ? 2 : 0 });", "retry", PLAYWRIGHT_CONFIG),
    invalid("playwright project retries", "import { defineConfig } from '@playwright/test'; export default defineConfig({ projects: [{ name: 'chromium', retries: 1 }] });", "retry", PLAYWRIGHT_CONFIG),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-flake-masking"])).resolves.toBeGreaterThan(0);
});
