import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import { buildSync } from "esbuild";
import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-spy-outliving-test.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const PROJECTS = mkdtempSync(join(tmpdir(), "spy-projects-"));
afterAll(() => { rmSync(PROJECTS, { recursive: true }); });

function testInProject(files: Readonly<Record<string, string>>, vitest = "^5.1.2"): string {
  const root = mkdtempSync(join(PROJECTS, "project-"));
  mkdirSync(join(root, "tooling"));
  const all = { "package.json": JSON.stringify({ devDependencies: { vitest } }), ...files };
  for (const [path, text] of Object.entries(all)) writeFileSync(join(root, path), text);
  return join(root, "user.test.ts");
}
const withSetup = (setup: string) => testInProject({
  "vitest.config.ts": 'export default { test: { setupFiles: ["./tooling/setup.ts"] } };',
  "tooling/setup.ts": setup,
});

const IMPORTS = 'import { afterEach, beforeEach, describe, expect, it, suite, test, vi } from "vitest";\nimport { api, services } from "./services";\n';
const OTHER_TEST = 'it("other", () => { run(); });\n';
const FAKE = 'vi.spyOn(services.user, "me").mockResolvedValue(user);';
const LEAK = `it("a", async () => { ${FAKE} await run(); });\n`;
const kept = (name: string, code: string) => ({ name, code: `${IMPORTS}${code}\n${OTHER_TEST}` });
const keptAlone = (name: string, code: string) => ({ name, code: IMPORTS + code });
const keptIn = (name: string, filename: string) => ({ name, filename, code: IMPORTS + LEAK + OTHER_TEST });
const inTest = (body: string) => `it("a", async () => { ${body} });`;

const reported = (name: string, code: string, spy: string, output: string | null) => ({
  name,
  code: IMPORTS + code,
  errors: [{
    messageId: "noSpyOutlivingTest",
    data: { name: spy },
    suggestions: output === null ? [] : [{ messageId: "declareWithUsing", output: IMPORTS + output }],
  }],
});
const leaves = (name: string, code: string, spy = "spy", output: string | null = null) =>
  reported(name, `${code}\n${OTHER_TEST}`, spy, output === null ? null : `${output}\n${OTHER_TEST}`);
const reportedIn = (name: string, filename: string) =>
  ({ ...leaves(name, LEAK, "_me", LEAK.replace("vi.spyOn", "using _me = vi.spyOn")), filename });

ruleTester().run("no-spy-outliving-test", rule, withDefaults({ filename: join(import.meta.dirname, "user.test.ts") }, {
  valid: [
    kept("a spy at module level", FAKE),
    kept("a spy in a suite", `describe("user", () => { ${FAKE} });`),
    kept("a spy in a hook", `beforeEach(() => { ${FAKE} });`),
    kept("a spy in a helper", `function signIn() { ${FAKE} }`),
    kept("a spy in a function of the test", inTest(`const signIn = () => { ${FAKE} }; signIn();`)),
    kept("a hook of an extended test", `const base = test.extend({}); base.beforeEach("a", () => { ${FAKE} });`),
    { name: "a test function from elsewhere", code: `import { it, vi } from "./runner";\n${LEAK}${OTHER_TEST}` },
    { name: "spyOn of another library", code: `import { it } from "vitest";\nimport { vi } from "./spies";\n${LEAK}${OTHER_TEST}` },
    { name: "a generated file", code: `// @generated\n${IMPORTS}${LEAK}${OTHER_TEST}` },
    kept("a plain spy", inTest('const me = vi.spyOn(services.user, "me"); await run(); expect(me).toHaveBeenCalled();')),
    kept("only fakes for one call", inTest('vi.spyOn(services.user, "me").mockResolvedValueOnce(user).mockImplementationOnce(load);')),
    kept("a fake inside withImplementation", inTest('const me = vi.spyOn(services.user, "me"); me.withImplementation(load, run);')),
    kept("a fake method that is only passed on", inTest('const me = vi.spyOn(services.user, "me"); run(me.mockReturnValue);')),
    kept("mockImplementation without a function", inTest('vi.spyOn(services.user, "me").mockImplementation();')),
    kept("using", inTest(`using me = ${FAKE} expect(me).toHaveBeenCalled();`)),
    kept("await using", inTest(`await using me = ${FAKE}`)),
    ...["mockRestore()", "mockReset()", "[Symbol.dispose]()"].map((call) =>
      kept(`the test calls ${call}`, inTest(`const me = ${FAKE} await run(); me${call.startsWith("[") ? "" : "."}${call};`))),
    kept("restored in a nested function", inTest(`const me = ${FAKE} onTestFinished(() => { me.mockRestore(); });`)),
    kept("a hook restores the member", `${LEAK}afterEach(() => { vi.mocked(services.user.me).mockRestore(); });`),
    kept("a hook resets the member", `${LEAK}afterEach(() => { services.user.me.mockReset(); });`),
    kept("another handle in the test is declared with using", inTest(`using me = vi.spyOn(services.user, "me"); ${FAKE}`)),
    ...["afterEach(() => { vi.restoreAllMocks(); });", "afterEach(vi.restoreAllMocks);", "beforeEach(() => { vi.resetAllMocks(); });", "function reset() { vi.restoreAllMocks(); }",
      "vi.setConfig({ restoreMocks: true });", "beforeAll(() => { vi.setConfig({ mockReset: true }); });"].map((code) => kept(code, `${LEAK}${code}`)),
    kept("the test gives back all spies", inTest(`${FAKE} await run(); vi.restoreAllMocks();`)),
    kept("the test restores the member", inTest(`${FAKE} await run(); vi.mocked(services.user.me).mockRestore();`)),
    kept("the test resets the member when it is finished", inTest(`${FAKE} onTestFinished(() => { (services.user.me as Mock).mockReset(); });`)),
    kept("a hook reads the spy", `${LEAK}afterEach(() => { expect(services.user.me).toHaveBeenCalled(); });`),
    kept("a hook puts the original back", `${LEAK}afterEach(() => { services.user.me = original; });`),
    ...['vi.mock("./services");', 'vi.doMock("./services", () => ({}));', 'vi.mock(import("./services"));', 'const user = { me: vi.fn().mockReturnValue(guest) };'].map((code) =>
      kept(`the file has ${code}`, `${code} ${LEAK}`)),
    kept("a stubbed global", inTest('vi.stubGlobal("store", fake); vi.spyOn(store, "get").mockReturnValue(user);')),
    kept("a stubbed global by its full name", inTest('vi.stubGlobal("fetch", fake); vi.spyOn(globalThis, "fetch").mockReturnValue(user);')),
    ...[["globalThis", "setTimeout"], ["window", "clearInterval"], ["globalThis", "setImmediate"], ["Date", "now"], ["performance", "now"], ["process", "nextTick"], ["globalThis", "queueMicrotask"],
      ["window", "requestAnimationFrame"], ["window", "cancelIdleCallback"]].map(([target, method]) =>
      kept(`fake timers replace ${target}.${method}`, inTest(`vi.useFakeTimers(); vi.spyOn(${target}, "${method}").mockReturnValue(1);`))),
    ...[
      ["passed to a function", `const me = ${FAKE} restoreLater(me);`],
      ["passed on the spot", 'restoreLater(vi.spyOn(services.user, "me").mockResolvedValue(user));'],
      ["put in a list", `const me = ${FAKE} const spies = [me];`],
      ["returned", `return ${FAKE}`],
      ["kept outside the test", `current = ${FAKE}`],
      ["assigned again", `let me = ${FAKE} me = null;`],
      ["taken apart", `const { mockRestore } = ${FAKE}`],
    ].map(([name, body]) => kept(`the spy is ${name}`, inTest(body ?? ""))),
    kept("a target made in the test", inTest('const client = makeClient(); vi.spyOn(client.user, "me").mockResolvedValue(user);')),
    kept("a fixture of the test", 'it("a", ({ client }) => { vi.spyOn(client, "me").mockResolvedValue(user); });'),
    kept("a target set anew by a hook", 'let client; beforeEach(() => { client = makeClient(); }); it("a", () => { vi.spyOn(client, "me").mockResolvedValue(user); });'),
    kept("a property that a hook sets anew", `beforeEach(() => { services.user = makeUser(); }); ${LEAK}`),
    kept("a non-null property that a hook sets anew", `beforeEach(() => { services.user = undefined; }); ${inTest('vi.spyOn(services.user!, "me").mockReturnValue(user);')}`),
    kept("a target of a suite", 'describe("user", () => { const client = makeClient(); it("a", () => { vi.spyOn(client, "me").mockReturnValue(user); }); });'),
    kept("a target of a loop", 'for (const row of rows) { const client = makeClient(); it("a", () => { vi.spyOn(client, "me").mockReturnValue(user); }); }'),
    kept("a target of a function that registers the test", 'function check(client) { it("a", () => { vi.spyOn(client, "me").mockReturnValue(user); }); }'),
    ...["afterAll", "beforeAll"].map((hook) => kept(`${hook} of a suite restores all spies`, `${LEAK}describe("user", () => { ${hook}(() => { vi.restoreAllMocks(); }); });`)),
    kept("a target that a call returns", inTest('vi.spyOn(makeClient(), "me").mockResolvedValue(user);')),
    ...[
      ["at module level", 'vi.spyOn(services.user, "me").mockResolvedValue(guest);'],
      ["in a suite", 'describe("user", () => { vi.spyOn(services.user, `me`); });'],
      ["in a hook", 'beforeEach(() => { vi.spyOn(services.user, "me"); });'],
      ["in a helper", 'function signOut() { vi.spyOn(services.user, "me").mockResolvedValue(null); }'],
    ].map(([name, code]) => kept(`also spied ${name}`, `${code} ${LEAK}`)),
    keptAlone("the only test", LEAK),
    keptAlone("the last test", `${OTHER_TEST}${LEAK}`),
    keptAlone("the only test, with a condition and in a suite", `describe.skipIf(ci)("user", () => { it.skipIf(ci)("a", async () => { ${FAKE} }); });`),
    keptAlone("the only test, in an old name for a suite", `suite.shuffle("user", () => { it("a", () => { ${FAKE} }); });`),
    keptIn("Vitest 3", testInProject({}, "^3.2.0")),
    keptIn("an unknown version", testInProject({}, "workspace:*")),
    ...[
      "restoreMocks: true", "mockReset: true", '"restoreMocks": isCi',
    ].map((option) => keptIn(`the configuration sets ${option}`, testInProject({ "vitest.config.ts": `export default { test: { ${option} } };` }))),
    ...[
      "afterEach(() => {\n  vi.restoreAllMocks();\n});",
      "beforeEach(() => vi.resetAllMocks());",
      "afterAll(stop);\nafterEach(() => {\n  vi.restoreAllMocks();\n});",
      "afterAll(() => {\n  stop();\n});\nafterEach(() => {\n  vi.restoreAllMocks();\n});",
      "vi.setConfig({ restoreMocks: true });",
      "afterAll(() => vi.restoreAllMocks());",
      "afterAll(stop); afterEach(() => {\n  vi.restoreAllMocks();\n});",
      "afterAll(() => {\n  stop();\n}); afterEach(() => vi.restoreAllMocks());",
      "register(() => {\n  afterAll(() => {\n    stop();\n  });\n  afterEach(() => {\n    vi.restoreAllMocks();\n  });\n});",
      "beforeAll(async () => {\n  await start();\n}, 60_000);\nafterEach(() => {\n  vi.restoreAllMocks();\n});",
      "afterAll(\n  async () => {\n    await stop();\n  },\n  10_000,\n);\nafterEach(() => {\n  vi.restoreAllMocks();\n});",
      "afterAll(() => server.close()); // stop\nafterEach(() => {\n  vi.restoreAllMocks();\n});",
      "afterAll(stop,\n);\nafterEach(() => {\n  vi.restoreAllMocks();\n});",
    ].map((setup) => keptIn(`the setup file has ${JSON.stringify(setup)}`, withSetup(setup))),
  ],
  invalid: [
    leaves("a bare statement is named after the method", LEAK, "_me", LEAK.replace("vi.spyOn", "using _me = vi.spyOn")),
    leaves("a const becomes using", inTest(`const me = ${FAKE} await run(); expect(me).toHaveBeenCalled();`), "me", inTest(`using me = ${FAKE} await run(); expect(me).toHaveBeenCalled();`)),
    leaves("a fake set later through the variable", inTest('const me = vi.spyOn(services.user, "me"); me.mockReturnValue(user); expect.soft(me).toHaveBeenCalled(); run(me.mock.calls); me();'), "me",
      inTest('using me = vi.spyOn(services.user, "me"); me.mockReturnValue(user); expect.soft(me).toHaveBeenCalled(); run(me.mock.calls); me();')),
    ...["mockImplementation(load)", "mockRejectedValue(error)", "mockReturnThis()", "mockReturnValue(user)", "mockThrow(error)", "mockName(name).mockReturnValueOnce(guest).mockReturnValue(user)"].map((fake) =>
      leaves(fake, inTest(`vi.spyOn(api, "load").${fake};`), "_load", inTest(`using _load = vi.spyOn(api, "load").${fake};`))),
    leaves("a getter", inTest('vi.spyOn(api, "url", "get").mockReturnValue(url);'), "_url", inTest('using _url = vi.spyOn(api, "url", "get").mockReturnValue(url);')),
    leaves("a global", inTest('vi.spyOn(console, "error").mockImplementation(ignore);'), "_error", inTest('using _error = vi.spyOn(console, "error").mockImplementation(ignore);')),
    leaves("a target of the file", `const client = makeClient(); ${inTest('vi.spyOn(client, "me").mockReturnValue(user);')}`, "_me", `const client = makeClient(); ${inTest('using _me = vi.spyOn(client, "me").mockReturnValue(user);')}`),
    ...["test", "it.concurrent", "it.only", "it.skipIf(ci)", "it.runIf(ci)", "it.fails", "it.sequential", "test.sequential.only"].map((call) =>
      leaves(call, `${call}("a", () => { ${FAKE} });`, "_me", `${call}("a", () => { using _me = ${FAKE} });`)),
    { ...leaves("globals", ""), code: `test("a", () => { ${FAKE} });\n${OTHER_TEST}`, errors: [{ messageId: "noSpyOutlivingTest" }] },
    ...[
      "afterAll(() => { vi.restoreAllMocks(); });", "beforeAll(vi.resetAllMocks);", "vi.setConfig({ testTimeout: 5 });", 'it("b", () => { vi.restoreAllMocks(); });', 'const note = "restoreAllMocks and mockReset: later";',
      'it("b", () => { vi.mocked(services.user.me).mockRestore(); });', 'vi.mock("./other");', 'vi.stubGlobal("store", fake);', "vi.useFakeTimers();",
      "const api = { list: vi.fn(), theme: vi.fn(), me: vi.fnord };",
      "beforeEach(() => { services.team = makeTeam(); });", "beforeEach(() => { run(services.user); });", 'it("b", () => { services.user = makeUser(); });',
      "afterEach(() => { expect(services.team.me).toBe(services.user.list); });",
    ].map((code) => leaves(`the file also has ${code}`, `${code}\n${LEAK}`, "_me", `${code}\n${LEAK.replace("vi.spyOn", "using _me = vi.spyOn")}`)),
    leaves("a timer without fake timers", inTest('vi.spyOn(globalThis, "setTimeout").mockReturnValue(1);'), "_setTimeout", inTest('using _setTimeout = vi.spyOn(globalThis, "setTimeout").mockReturnValue(1);')),
    leaves("the test reads the member", inTest(`${FAKE} expect(services.user.me).toHaveBeenCalled();`), "_me", inTest(`using _me = ${FAKE} expect(services.user.me).toHaveBeenCalled();`)),
    leaves("a longer path to the target", inTest('vi.spyOn(services.platform.user, "me").mockReturnValue(user);'), "_me", inTest('using _me = vi.spyOn(services.platform.user, "me").mockReturnValue(user);')),
    leaves("a target declared below the test", `${inTest('vi.spyOn(client, "me").mockReturnValue(user);')} const client = makeClient();`, "_me", `${inTest('using _me = vi.spyOn(client, "me").mockReturnValue(user);')} const client = makeClient();`),
    leaves("another computed method is spied outside the tests", `vi.spyOn(api, other); ${inTest("vi.spyOn(api, method).mockReturnValue(user);")}`),
    leaves("a function of the test spies the method too", inTest(`${FAKE} const again = () => { vi.spyOn(services.user, "me"); };`), "_me", inTest(`using _me = ${FAKE} const again = () => { vi.spyOn(services.user, "me"); };`)),
    leaves("an extended test", `const signedIn = test.extend({}); signedIn("a", () => { ${FAKE} });`, "_me", `const signedIn = test.extend({}); signedIn("a", () => { using _me = ${FAKE} });`),
    leaves("another method is spied outside the tests", `beforeEach(() => { vi.spyOn(services.user, "list"); vi.spyOn(api, "me"); }); ${LEAK}`, "_me", `beforeEach(() => { vi.spyOn(services.user, "list"); vi.spyOn(api, "me"); }); ${LEAK.replace("vi.spyOn", "using _me = vi.spyOn")}`),
    leaves("another test uses using", `${LEAK}${inTest(`using me = ${FAKE}`)}`, "_me", `${LEAK.replace("vi.spyOn", "using _me = vi.spyOn")}${inTest(`using me = ${FAKE}`)}`),
    ...[
      ["a table", "it.each(rows)(\"a\", () => { ", "});"],
      ["a tagged table", "it.each`x`(\"a\", () => { ", "});"],
      ["a list of cases", "it.for(rows)(\"a\", () => { ", "});"],
      ["a table with a modifier", "it.each(rows).skip(\"a\", () => { ", "});"],
      ["a loop", "for (const row of rows) { it(\"a\", () => { ", "}); }"],
      ["a counting loop", "for (let i = 0; i < 2; i += 1) { it(\"a\", () => { ", "}); }"],
      ["a loop over keys", "for (const key in rows) { it(\"a\", () => { ", "}); }"],
      ["a while loop", "while (next()) { it(\"a\", () => { ", "}); }"],
      ["a do loop", "do { it(\"a\", () => { ", "}); } while (next());"],
      ["a function that takes the tests", "forAll(rows, () => { it(\"a\", () => { ", "}); });"],
      ["forEach", "rows.forEach((row) => { it(\"a\", () => { ", "}); });"],
      ["a table of suites", "describe.each(rows)(\"user\", () => { it(\"a\", () => { ", "}); });"],
      ["a function that registers the test", "function check(row) { it(\"a\", () => { ", "}); }"],
    ].map(([name = "", before = "", after = ""]) => reported(name, `${before}${FAKE} ${after}`, "_me", `${before}using _me = ${FAKE} ${after}`)),
    reported("a concurrent test runs later", `${LEAK}it.concurrent("b", () => { run(); });`, "_me", `${LEAK.replace("vi.spyOn", "using _me = vi.spyOn")}it.concurrent("b", () => { run(); });`),
    reportedIn("Vitest 4", testInProject({}, "~4.1.0")),
    reportedIn("options that are off", testInProject({ "vitest.config.ts": "export default { test: { restoreMocks: false, mockReset: false } };" })),
    ...[
      "afterEach(cleanup);\n\nafterAll(async () => {\n  await stop();\n  vi.restoreAllMocks();\n});",
      "beforeAll(() => {\r\n  vi.resetAllMocks();\r\n});\r\nafterEach(cleanup);",
      "beforeEach(() => {\n  save.mockReset();\n});",
    ].map((setup) => reportedIn(`the setup file has ${JSON.stringify(setup)}`, withSetup(setup))),
    leaves("a nested block", inTest(`if (signedIn) { ${FAKE} } await run();`)),
    leaves("a const in a nested block", inTest(`if (signedIn) { const me = ${FAKE} expect(me).not.toHaveBeenCalled(); } await run();`)),
    leaves("a returned promise", `it("a", () => { ${FAKE} return run(); });`),
    leaves("a promise returned from a branch", inTest(`${FAKE} if (signedIn) { return run(); }`)),
    leaves("a taken name", inTest(`const _me = 1; ${FAKE}`)),
    leaves("a name taken at module level", `const _me = 1; ${LEAK}`),
    leaves("a computed method", inTest("vi.spyOn(api, method).mockReturnValue(user);")),
    leaves("a method that is no name", inTest('vi.spyOn(api, "load-all").mockReturnValue(user);')),
    leaves("a method that is no pattern either", inTest('vi.spyOn(api, "load(").mockReturnValue(user);')),
    ...[["another object", "api"], ["the same object", "services.user"]].map(([name, target]) => {
      const fakes = [FAKE, `vi.spyOn(${target}, "me").mockReturnValue(guest);`];
      const { errors, ...first } = leaves(`one method name on ${name} gets one suggestion`, inTest(fakes.join(" ")), "_me", inTest(`using _me = ${fakes.join(" ")}`));
      return { ...first, errors: [...errors, { messageId: "noSpyOutlivingTest", suggestions: [] }] };
    }),
    {
      name: "two tests can use the same name",
      code: `${IMPORTS}${LEAK}${LEAK}${OTHER_TEST}`,
      errors: [`${LEAK.replace("vi.spyOn", "using _me = vi.spyOn")}${LEAK}`, `${LEAK}${LEAK.replace("vi.spyOn", "using _me = vi.spyOn")}`].map((output) =>
        ({ messageId: "noSpyOutlivingTest", suggestions: [{ messageId: "declareWithUsing", output: `${IMPORTS}${output}${OTHER_TEST}` }] })),
    },
    leaves("a let", inTest(`let me = ${FAKE} expect(me).toHaveBeenCalled();`)),
    leaves("two variables in one declaration", inTest(`const me = ${FAKE.slice(0, -1)}, page = 1;`)),
    leaves("a longer chain", inTest(`${FAKE.slice(0, -1)}.getMockName();`)),
    leaves("returns that are awaited or empty, or belong to another function", `it("a", async () => { ${FAKE} rows.map((row) => { return row; }); if (done) return; return await run(); });`, "_me",
      `it("a", async () => { using _me = ${FAKE} rows.map((row) => { return row; }); if (done) return; return await run(); });`),
  ],
}));

it("starts every file afresh when one run lints several", () => {
  const root = dirname(testInProject({
    "first.test.ts": `${IMPORTS}${LEAK}${OTHER_TEST}`,
    "restored.test.ts": `${IMPORTS}vi.mock("./services"); ${LEAK}${OTHER_TEST}afterEach(() => { vi.restoreAllMocks(); });`,
    "second.test.ts": `${IMPORTS}${LEAK}${OTHER_TEST}`,
    "oxlint.json": JSON.stringify({ plugins: [], categories: { correctness: "off" }, jsPlugins: ["./plugin.mjs"], rules: { "sarj/no-spy-outliving-test": "warn" } }),
  }));
  buildSync({
    stdin: { contents: 'import rule from "./no-spy-outliving-test.js"; export default { meta: { name: "sarj" }, rules: { "no-spy-outliving-test": rule } };', resolveDir: join(import.meta.dirname, "../../src/rules") },
    bundle: true, format: "esm", platform: "node", outfile: join(root, "plugin.mjs"),
  });
  const files = ["first.test.ts", "restored.test.ts", "second.test.ts"];
  const { stdout } = spawnSync(join(import.meta.dirname, "../../node_modules/.bin/oxlint"), ["--config", "oxlint.json", "--threads", "1", "--format", "json", ...files], { cwd: root, encoding: "utf8", timeout: 30_000 });
  const { diagnostics } = JSON.parse(stdout) as { diagnostics: { filename: string }[] };
  expect(diagnostics.map(({ filename }) => filename).toSorted()).toEqual(["first.test.ts", "second.test.ts"]);
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-spy-outliving-test"])).resolves.toBeGreaterThan(0);
});
