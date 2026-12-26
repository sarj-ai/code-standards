import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-redundant-mock-clear-hook.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const VITEST_4 = mkdtempSync(join(tmpdir(), "vitest-4-"));
writeFileSync(join(VITEST_4, "package.json"), '{"devDependencies":{"vitest":"^4.0.0"}}');
afterAll(() => { rmSync(VITEST_4, { recursive: true }); });

function testInVitest5Project(files: Readonly<Record<string, string>>): string {
  const root = mkdtempSync(join(VITEST_4, "project-"));
  const app = join(root, "packages", "app");
  mkdirSync(app, { recursive: true });
  mkdirSync(join(root, "tooling"));
  for (const [path, text] of Object.entries({ "package.json": '{"devDependencies":{"vitest":"^5.1.2"}}', ...files })) writeFileSync(join(root, path), text);
  return join(app, "save.test.ts");
}
const CLEAR_IN_HOOK = "beforeEach(() => { vi.clearAllMocks(); }); it(name, () => { vi.fn(); });\nexport { beforeEach };\n";

const IMPORTS = 'import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from "vitest";\n';
const USES = "it(name, () => { vi.fn(); });\nexport { afterEach, beforeEach };\n";
const errors = [{ messageId: "noRedundantMockClearHook" }];
const kept = (name: string, code: string) => ({ name, code: IMPORTS + code });
const reported = (name: string, code: string, output: string | null, count = 1) =>
  ({ name, code: IMPORTS + code, output: output === null ? null : IMPORTS + output, errors: Array.from({ length: count }, () => errors).flat() });

ruleTester().run("no-redundant-mock-clear-hook", rule, withDefaults({ filename: join(import.meta.dirname, "save.test.ts") }, {
  valid: [
    ...["^4.0.0 || ^5.0.0", "workspace:*"].map((range) => {
      const folder = mkdtempSync(join(VITEST_4, "range-"));
      writeFileSync(join(folder, "package.json"), JSON.stringify({ devDependencies: { vitest: range } }));
      return { name: `an unclear version, ${range}`, filename: join(folder, "save.test.ts"), code: `${IMPORTS}beforeEach(() => { vi.clearAllMocks(); });` };
    }),
    ...[
      ["the configuration turns clearing off", { "vitest.config.ts": "export default { test: { clearMocks: false } };" }],
      ["the configuration computes the setting", { "vite.config.mts": "export default { test: { clearMocks: isLocal } };" }],
      ["a quoted key", { "vitest.config.js": 'export default { test: { "clearMocks": false } };' }],
      ["a project file beside the test", { "packages/app/vitest.unit.config.ts": "export default { test: { clearMocks: false } };" }],
      ["a shared file that the configuration imports", { "vitest.config.ts": 'import { shared } from "./shared.js";', "shared.ts": "export const shared = { clearMocks: false };" }],
      ["a shared file that a project extends", { "vitest.config.ts": 'export default { test: { projects: [{ extends: "./shared.mjs" }] } };', "shared.mjs": "export default { test: { clearMocks: false } };" }],
      ["a folder with an index", { "vitest.config.ts": 'import base from "./tooling";', "tooling/index.ts": "export default { test: { clearMocks: false } };" }],
      ["a script names the configuration", { "package.json": '{"scripts":{"test":"vitest run --config tooling/unit.ts"},"devDependencies":{"vitest":"^5.1.2"}}', "tooling/unit.ts": "export default { test: { clearMocks: false } };" }],
      ["a listed project", { "vitest.config.ts": 'export default { test: { projects: ["./tooling/unit.ts"] } };', "tooling/unit.ts": "export default { test: { clearMocks: false } };" }],
      ["a base file named through a URL", { "vitest.config.ts": 'export default { extends: fileURLToPath(new URL("./tooling/base.ts", import.meta.url)) };', "tooling/base.ts": "export default { test: { clearMocks: false } };" }],
      ["a setup file", { "vitest.config.ts": 'export default { test: { setupFiles: ["./tooling/setup.ts"] } };', "tooling/setup.ts": "vi.setConfig({ clearMocks: false });" }],
      ["a JSON file", { "vitest.config.ts": 'import base from "./base.json" with { type: "json" };', "base.json": '{"test":{"clearMocks":false}}' }],
      ["a value that only starts with true", { "vitest.config.ts": "export default { test: { clearMocks: true && isLocal } };" }],
      ["a setup file without a dot", { "vitest.config.ts": 'export default { test: { setupFiles: ["tooling/setup.ts"] } };', "tooling/setup.ts": "vi.setConfig({ clearMocks: false });" }],
      ["a setup file from the project root", { "vitest.config.ts": 'export default { test: { setupFiles: ["/tooling/setup.ts"] } };', "tooling/setup.ts": "vi.setConfig({ clearMocks: false });" }],
      ["the short option", { "package.json": JSON.stringify({ scripts: { test: 'vitest run -c tooling/unit.ts' }, devDependencies: { vitest: "^5.1.2" } }), "tooling/unit.ts": "export default { test: { clearMocks: false } };" }],
      ["the option behind a quoted argument", { "package.json": JSON.stringify({ scripts: { test: 'vitest run --exclude "e2e/**" --config tooling/unit.ts' }, devDependencies: { vitest: "^5.1.2" } }), "tooling/unit.ts": "export default { test: { clearMocks: false } };" }],
      ["a setting behind the end of a comment", { "vitest.config.ts": "/**\n * Settings.\n */ export default { test: { clearMocks: false } };" }],
      ["files that import each other", { "vitest.config.ts": 'import "./one";', "one.ts": 'import "./vitest.config"; import "./two";', "two.ts": "export const clearMocks = false;" }],
    ].map(([name, files]) => ({ name: name as string, filename: testInVitest5Project(files as Record<string, string>), code: IMPORTS + CLEAR_IN_HOOK })),
    kept("the file changes the settings", "vi.setConfig({ clearMocks: false }); beforeEach(() => { vi.clearAllMocks(); });"),
    kept("the file passes settings from elsewhere", "vi.setConfig(settings); beforeEach(() => { vi.clearAllMocks(); });"),
    kept("a setting behind a nested object", "vi.setConfig({ sequence: { hooks: name }, clearMocks: false }); beforeEach(() => { vi.clearAllMocks(); });"),
    kept("the file spreads settings behind a call", "vi.setConfig({ testTimeout: Number(limit), ...settings }); beforeEach(() => { vi.clearAllMocks(); });"),
    kept("the file spreads settings", "vi.setConfig({ ...settings }); beforeEach(() => { vi.clearAllMocks(); });"),
    { name: "Vitest 4 does not clear by itself", filename: join(VITEST_4, "save.test.ts"), code: `${IMPORTS}beforeEach(() => { vi.clearAllMocks(); });` },
    { name: "another framework", code: 'import { beforeEach, vi } from "other"; beforeEach(() => { vi.clearAllMocks(); });' },
    kept("a clear between two phases of a test", "it(name, () => { run(); vi.clearAllMocks(); run(); });"),
    kept("a once-per-file hook", "afterAll(() => { vi.clearAllMocks(); });"),
    kept("a reset also drops implementations", "beforeEach(() => { vi.resetAllMocks(); save.mockReset(); });"),
    kept("a call in front of the clear", "beforeEach(() => { render(); vi.clearAllMocks(); });"),
    kept("a constructor in front of the clear", "beforeEach(() => { state.value = new Store(); vi.clearAllMocks(); });"),
    kept("a template tag in front of the clear", "beforeEach(() => { state.value = sql`x`; vi.clearAllMocks(); });"),
    kept("a dynamic import in front of the clear", 'beforeEach(async () => { await import("./page"); vi.clearAllMocks(); });'),
    kept("timers that run callbacks in front of the clear", "beforeEach(() => { vi.runAllTimers(); vi.clearAllMocks(); });"),
    kept("an earlier hook calls code", "beforeEach(() => { render(); }); beforeEach(() => { vi.clearAllMocks(); });"),
    kept("an earlier hook runs a named callback", "beforeEach(render); beforeEach(() => { vi.clearAllMocks(); });"),
    kept("an outer hook below the suite calls code", "describe(name, () => { beforeEach(() => { vi.clearAllMocks(); }); }); beforeEach(() => { render(); });"),
    kept("an outer suite's hook calls code", "describe(name, () => { beforeEach(() => { render(); }); describe(other, () => { beforeEach(() => { vi.clearAllMocks(); }); }); });"),
    kept("teardown asserts on calls", "afterEach(() => { expect(save).not.toHaveBeenCalled(); vi.clearAllMocks(); });"),
    kept("teardown reads recorded calls", "afterEach(() => { vi.clearAllMocks(); }); afterAll(() => { report(save.mock.calls); });"),
    kept("teardown defined elsewhere", "afterEach(() => { vi.clearAllMocks(); }); afterEach(checkCalls);"),
    ...[
      ["aroundEach reads calls", "aroundEach(async (run) => { await run(); expect(save).not.toHaveBeenCalled(); });"],
      ["onTestFinished reads calls", "beforeEach(() => { onTestFinished(checkCalls); });"],
      ["a returned teardown reads calls", "beforeEach(() => () => { expect(save).not.toHaveBeenCalled(); });"],
      ["another teardown asserts", "afterAll(() => { assert.equal(calls, 0); });"],
      ["another teardown reads the last call", "afterAll(() => { report(vi.mocked(save).lastCall); });"],
      ["a local helper may read calls", "function checkCalls() {} afterAll(() => { checkCalls(); });"],
      ["a method of a local value may read calls", "const check = makeCheck(); afterAll(() => { check.quiet(); });"],
      ["an imported helper of the project may read calls", 'import { quiet } from "./quiet"; afterAll(() => { quiet(); });'],
      ["a returned helper may read calls", "beforeEach(() => quiet);"],
      ["a returned function may call a reader", "beforeEach(() => () => { quiet(); });"],
      ["a braced hook may return a teardown", "beforeEach(() => { if (shared) { return quiet; } });"],
      ["a setup hook defined elsewhere may return a teardown", "beforeEach(setup);"],
      ["a later suite reads calls before its tests", "describe(name, () => { beforeAll(() => { expect(save).not.toHaveBeenCalled(); }); });"],
      ["a later suite calls a local helper before its tests", "function quiet() {} describe(name, () => { beforeAll(() => { quiet(); }); });"],
      ["a once-per-file setup returns a teardown", "beforeAll(() => () => { quiet(); });"],
      ["a helper behind a path alias may read calls", 'import { quiet } from "test/helpers"; afterAll(() => { quiet(); });'],
      ["a renamed base test has fixtures", "const check = base.extend({ page: openPage });"],
      ["a renamed test from another module may have fixtures", 'import { test as scenario } from "./fixtures";'],
      ["a named test from another module may have fixtures", 'import { pageTest } from "./fixtures";'],
      ["a test from another module may have fixtures", 'import { test } from "./fixtures";'],
      ["a fixture reads calls after its test", "const test = it.extend({ page: async ({}, use) => { await use(); expect(save).not.toHaveBeenCalled(); } });"],
    ].map(([name = "", code = ""]) => kept(name, `${code} afterEach(() => { vi.clearAllMocks(); });`)),
    kept("an outer aroundEach calls code", "aroundEach(async (run) => { render(); await run(); }); beforeEach(() => { vi.clearAllMocks(); });"),
    kept("a hook of an extended test calls code", "test.beforeEach(() => { render(); }); beforeEach(() => { vi.clearAllMocks(); });"),
    kept("a fixture starts after Vitest's clear", "beforeEach(({ page }) => { vi.clearAllMocks(); });"),
    kept("other work runs during an await", "beforeEach(async () => { await ready; vi.clearAllMocks(); });"),
    kept("a fake with its own mockClear", "const save = new FakeSave(); beforeEach(() => { save.mockClear(); });"),
    kept("a fake from a factory", "const save = makeSave(); beforeEach(() => { save.mockClear(); });"),
    kept("a fake inside a local object", "const api = { save: new FakeSave() }; beforeEach(() => { api.save.mockClear(); });"),
    kept("a fake of another library", 'import fetchMock from "@fetch-mock/vitest"; beforeEach(() => { fetchMock.mockClear(); });'),
    kept("an imported value of a module that is not mocked", 'import meta from "./button.stories"; vi.mock("./other"); beforeEach(() => { meta.args.click.mockClear(); vi.mocked(meta.load).mockClear(); });'),
    kept("a value that vi.mocked only types", 'import meta from "./button.stories"; const click = vi.mocked(meta.args.click); beforeEach(() => { click.mockClear(); });'),
    kept("an object that has a mock and its own mockClear", "const store = { change: vi.fn(), mockClear() {} }; beforeEach(() => { store.mockClear(); });"),
    kept("a suite helper registers a hook that calls code", "function describeSignedIn(body) { describe(name, () => { beforeEach(() => { login(); }); body(); }); } describeSignedIn(() => { beforeEach(() => { vi.clearAllMocks(); }); });"),
    kept("a helper registers a hook that calls code", "function setup() { beforeEach(() => { render(); }); } setup(); beforeEach(() => { vi.clearAllMocks(); });"),
    kept("a call that takes arguments", "beforeEach(() => { save.mockClear(true); });"),
    { name: "a type-only import", code: 'import type { Mock } from "vitest"; beforeEach(() => { vi.clearAllMocks(); });' },
    kept("a conditional clear", "beforeEach(() => { if (shared) { vi.clearAllMocks(); } });"),
    kept("a receiver with an effect", "beforeEach(() => { makeMock().mockClear(); mocks[next()].mockClear(); vi.mocked(makeMock()).mockClear(); });"),
  ],
  invalid: [
    ...["vi.setConfig({ testTimeout: 10_000 });", "const setConfig = vi.fn(); setConfig(options);"].map((code) =>
      reported(`unrelated settings: ${code}`, `${code}\nbeforeEach(() => { vi.clearAllMocks(); });\n${USES}`, `${code}\n${USES}`)),
    ...[
      ["the configuration says what is the default", { "vitest.config.ts": "export default { test: { clearMocks: true } };" }],
      ["the configuration sets something else", { "vitest.config.ts": 'import "./missing"; export default { test: { globals: false } };' }],
      ["an alias names a file that mentions the setting", { "vitest.config.ts": 'export default { resolve: { alias: { app: "./app.ts" } } };', "app.ts": "export const clearMocks = false;" }],
      ["a comment names the setting", { "vitest.config.ts": "// Vitest 5 turns clearMocks on.\nexport default {};" }],
      ["a block comment names the setting", { "vitest.config.ts": "/**\n * Vitest 5 turns clearMocks on.\n */\nexport default {};" }],
      ["an assignment of the default", { "vitest.config.ts": "test.clearMocks = true;" }],
      ["a script name and another tool's section", { "package.json": '{"scripts":{"x":"node clear-mocks.mjs"},"jest":{"clearMocks":false},"devDependencies":{"vitest":"^5.1.2"}}' }],
      ["a test about Vitest is no configuration", { "vitest-setup.test.ts": "const clearMocks = false;", "vite.plugin.test.ts": "const clearMocks = false;" }],
      ["another tool's file mentions the setting", { "jest.config.ts": "export default { clearMocks: false };" }],
    ].map(([name, files]) => ({
      name: name as string, filename: testInVitest5Project(files as Record<string, string>), errors,
      code: IMPORTS + CLEAR_IN_HOOK, output: `${IMPORTS} it(name, () => { vi.fn(); });\nexport { beforeEach };\n`,
    })),
    reported("the only statement goes with its hook and blank line", `\nbeforeEach(() => {\n  vi.clearAllMocks();\n});\n\nafterEach(stop);\n${USES}`, `\nafterEach(stop);\n${USES}`),
    reported("other statements stay", `beforeEach(() => {\n  vi.clearAllMocks();\n  save.mockResolvedValue(1);\n});\n${USES}`, `beforeEach(() => {\n  save.mockResolvedValue(1);\n});\n${USES}`),
    reported("setup in front cannot call a mock", `beforeEach(() => { vi.stubEnv("A", "1"); save.mockReturnValue(vi.fn()); state.value = null; state.run = () => run(); vi.clearAllMocks(); });\n${USES}`,
      `beforeEach(() => { vi.stubEnv("A", "1"); save.mockReturnValue(vi.fn()); state.value = null; state.run = () => run();  });\n${USES}`),
    reported("several clears are one finding", `const save = vi.fn();\nconst api = { load: vi.fn() };\nbeforeEach(() => {\n  save.mockClear();\n  api.load.mockClear();\n  vi.mocked(save).mockClear();\n});\n${USES}`, `const save = vi.fn();\nconst api = { load: vi.fn() };\n${USES}`),
    reported("mocks of a mocked module", `import { save } from "./save";\nvi.mock("./save");\nbeforeEach(() => {\n  vi.mocked(save).mockClear();\n});\n${USES}`, `import { save } from "./save";\nvi.mock("./save");\n${USES}`),
    reported("mocks of a module mocked by its import", `import * as api from "./api";\nvi.mock(import("./api"));\nbeforeEach(() => {\n  api.save.mockClear();\n});\n${USES}`, `import * as api from "./api";\nvi.mock(import("./api"));\n${USES}`),
    reported("a typed mock of a mocked module", `import { load } from "./save";\nvi.mock("./save");\nconst save = vi.mocked(load);\nbeforeEach(() => {\n  save.mockClear();\n});\n${USES}`, `import { load } from "./save";\nvi.mock("./save");\nconst save = vi.mocked(load);\n${USES}`),
    reported("hoisted mocks", `const mocks = vi.hoisted(() => ({ save: vi.fn() }));\nbeforeEach(() => {\n  mocks.save.mockClear();\n});\n${USES}`, `const mocks = vi.hoisted(() => ({ save: vi.fn() }));\n${USES}`),
    reported("a clear in afterEach after other teardown", `afterEach(() => {\n  server.stop();\n  vi.clearAllMocks();\n});\n${USES}`, `afterEach(() => {\n  server.stop();\n});\n${USES}`),
    reported("an expression body", `beforeEach(() => vi.clearAllMocks());\n${USES}`, USES),
    reported("a hook in a suite that ends before it does not run first", `describe(name, () => { beforeEach(() => { render(); }); });\nbeforeEach(() => { vi.clearAllMocks(); });\n${USES}`,
      `describe(name, () => { beforeEach(() => { render(); }); });\n${USES}`),
    reported("a silent earlier hook", `beforeEach(() => { state.value = 1; });\nbeforeEach(() => { vi.clearAllMocks(); });\n${USES}`, `beforeEach(() => { state.value = 1; });\n${USES}`),
    reported("only the clear in front of a call", `beforeEach(() => {\n  vi.clearAllMocks();\n  render();\n  vi.clearAllMocks();\n});\n${USES}`, `beforeEach(() => {\n  render();\n  vi.clearAllMocks();\n});\n${USES}`),
    reported("Windows line endings", `beforeEach(() => {\r\n  vi.clearAllMocks();\r\n  save.mockReturnValue(1);\r\n});\r\n${USES}`, `beforeEach(() => {\r\n  save.mockReturnValue(1);\r\n});\r\n${USES}`),
    reported("a trailing comment needs a person", `beforeEach(() => {\n  vi.clearAllMocks(); // forget old calls\n  save.mockReturnValue(1);\n});\n${USES}`, null),
    reported("a hook without braces around it needs a person", `if (shared) beforeEach(() => { vi.clearAllMocks(); });\n${USES}`, null),
    reported("lines that would join without semicolons need a person", `const list = names\nbeforeEach(() => { vi.clearAllMocks(); });\n[1].forEach(run);\n${USES}`, null),
    reported("removed neighbours do not hide lines that would join", `const list = names\nbeforeEach(() => { vi.clearAllMocks(); });\nafterEach(() => { vi.clearAllMocks(); });\n[1].forEach(run);\n${USES}`, null, 2),
    reported("a hook with a timeout needs a person", `beforeEach(() => { vi.clearAllMocks(); }, timeout());\n${USES}`, null),
    reported("teardown that only calls packages and globals", `import { cleanup } from "@testing-library/react";\nafterEach(() => {\n  cleanup();\n  localStorage.clear();\n  vi.clearAllMocks();\n});\n${USES}`, `import { cleanup } from "@testing-library/react";\nafterEach(() => {\n  cleanup();\n  localStorage.clear();\n});\n${USES}`),
    reported("a comment needs a person", `// Forget the calls of the last test.\nbeforeEach(() => { vi.clearAllMocks(); });\n${USES}`, null),
    {
      name: "cleanup of rendered components is no teardown check",
      code: 'import { cleanup } from "@testing-library/react";\nimport { afterEach, vi } from "vitest";\nafterEach(cleanup);\nafterEach(() => { vi.clearAllMocks(); });\nvi.fn();\n',
      output: 'import { cleanup } from "@testing-library/react";\nimport { afterEach, vi } from "vitest";\nafterEach(cleanup);\nvi.fn();\n',
      errors,
    },
    {
      name: "imports that nothing else uses go too",
      code: 'import { beforeEach, it, vi } from "vitest";\n\nbeforeEach(() => {\n  vi.clearAllMocks();\n});\n\nit("x", run);\n',
      output: 'import { it } from "vitest";\n\nit("x", run);\n',
      errors,
    },
    {
      name: "one fix covers every hook of the file and the import they share",
      code: 'import { beforeEach, describe, vi } from "vitest";\ndescribe("a", () => {\n  beforeEach(() => { vi.clearAllMocks(); });\n});\ndescribe("b", () => {\n  beforeEach(() => { vi.clearAllMocks(); });\n});\nvi.fn();\n',
      output: 'import { describe, vi } from "vitest";\ndescribe("a", () => {\n});\ndescribe("b", () => {\n});\nvi.fn();\n',
      errors: [...errors, ...errors],
    },
    {
      name: "an emptied import goes as a whole",
      code: 'import { run } from "./run";\nimport { beforeEach, vi } from "vitest";\nbeforeEach(() => { vi.clearAllMocks(); });\nrun();\n',
      output: 'import { run } from "./run";\nrun();\n',
      errors,
    },
    ...[
      ["the only import keeps the file a module", 'import { beforeEach, vi } from "vitest";\n'],
      ["a namespace import needs a person", 'import * as vitest from "vitest";\nimport { run } from "./run";\nimport tests, { beforeEach, vi } from "vitest";\n'],
      ["a comment inside the import needs a person", 'import { run } from "./run";\nimport { beforeEach, /* mocks */ vi } from "vitest";\n'],
      ["a comment above the import needs a person", 'import { run } from "./run";\n// First.\nimport { beforeEach, vi } from "vitest";\n'],
    ].map(([name = "", imports = ""]) => ({ name, code: `${imports}beforeEach(() => { vi.clearAllMocks(); });\nrun();\n`, output: null, errors })),
    {
      name: "renamed imports",
      code: 'import { beforeEach as setup, vi as mocks } from "vitest";\nsetup(() => { mocks.clearAllMocks(); });\nsetup(run); mocks.fn();\n',
      output: 'import { beforeEach as setup, vi as mocks } from "vitest";\nsetup(run); mocks.fn();\n',
      errors,
    },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-redundant-mock-clear-hook"])).resolves.toBeGreaterThan(0);
});
