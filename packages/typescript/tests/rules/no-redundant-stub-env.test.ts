import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-redundant-stub-env.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const PROJECTS = mkdtempSync(join(tmpdir(), "stub-env-projects-"));
afterAll(() => { rmSync(PROJECTS, { recursive: true }); });

const ENV = 'env: { API_URL: "https://api.example.test", BUCKET: `files`, LEVEL: "a", EMPTY: "", MAIL: "a@example.test", APP_ENV: "test", MODE: "test", NODE_ENV: "test", TZ: "UTC", FROM_CODE: read() }';
const configured = (test: string) => `import { defineConfig } from "vitest/config"; export default defineConfig({ test: { ${test} } });`;

function testInProject(files: Readonly<Record<string, string>>): string {
  const root = mkdtempSync(join(PROJECTS, "project-"));
  for (const [path, text] of Object.entries({ "package.json": "{}", ...files })) {
    mkdirSync(dirname(join(root, path)), { recursive: true });
    writeFileSync(join(root, path), text);
  }
  return join(root, "src/user.test.ts");
}
const withConfig = (config: string) => testInProject({ "vitest.config.ts": config });

const VI = 'import { beforeAll, beforeEach, describe, it, vi } from "vitest"; ';
const STUB = 'vi.stubEnv("API_URL", "https://users.test");';
const HOISTED = `${VI}vi.hoisted(() => { ${STUB} });`;
const silent = (name: string, code: string) => ({ name, code: VI + code });
const silentIn = (name: string, filename: string) => ({ name, filename, code: HOISTED });
const report = (name = "API_URL") => ({ messageId: "noRedundantStubEnv" as const, data: { name } });
const reported = (name: string, code: string) => ({ name, code: VI + code, errors: [report()] });
const reportedIn = (name: string, filename: string) => ({ name, filename, code: HOISTED, errors: [report()] });

ruleTester().run("no-redundant-stub-env", rule, withDefaults({ filename: withConfig(configured(ENV)) }, {
  valid: [
    silent("value in a string", `${STUB} expect(url).toBe("https://users.test/me");`),
    silent("host in a template", `${STUB} expect(url).toBe(\`wss://users.test/\${id}\`);`),
    silent("host in a regular expression", `${STUB} expect(url).toMatch(/users\\.test/);`),
    { ...silent("host in JSX text", `${STUB} render(<p>users.test</p>);`), filename: withConfig(configured(ENV)).replace(/ts$/u, "tsx") },
    silent("plain value as a word", 'vi.stubEnv("BUCKET", "media"); expect(path).toBe("gs://media/a.png");'),
    silent("value before a hyphen", 'vi.stubEnv("BUCKET", "media"); expect(name).toBe("media-uploads");'),
    silent("value after an underscore", 'vi.stubEnv("BUCKET", "media"); expect(name).toBe("old_media");'),
    silent("value as a subdomain", 'vi.stubEnv("BUCKET", "media"); expect(url).toBe("https://media.storage.test");'),
    silent("host below a subdomain", `${STUB} expect(url).toBe("https://t1.users.test/");`),
    silent("object key", 'vi.stubEnv("BUCKET", "media"); expect(sizes).toEqual({ media: 1 });'),
    silent("part of a value built at run time", 'vi.stubEnv("BUCKET", "media"); vi.stubEnv("OTHER", `media-${id}`);'),
    silent("file that replaces process.env", `${STUB} process.env = {};`),
    silent("file that reads import.meta.env", `${STUB} expect(import.meta.env).toEqual({});`),
    silent("name read later", `${STUB} expect(setting("API_URL")).toBeDefined();`),
    silent("name stubbed again", `${STUB} it("a", () => { vi.stubEnv("API_URL", "https://other.test"); });`),
    silent("stub in a test", `it("a", () => { ${STUB} });`),
    silent("stub in a helper", `function setUp() { ${STUB} }`),
    silent("stub in a function of a hook", `beforeEach(() => { const setUp = () => { ${STUB} }; setUp(); });`),
    silent("stub under a condition", `beforeEach(() => { if (remote) { ${STUB} } });`),
    silent("hook of a suite", `describe("a", () => { beforeEach(() => { ${STUB} }); });`),
    silent("hook under a condition", `if (remote) { beforeEach(() => { ${STUB} }); }`),
    silent("callback of another function", `register(() => { ${STUB} });`),
    { name: "hook from another module", code: `import { vi } from "vitest"; import { beforeEach } from "./hooks"; beforeEach(() => { ${STUB} });` },
    { name: "local object named vi", code: `const vi = { stubEnv() {} }; ${STUB}` },
    silent("value built at run time", 'vi.stubEnv("API_URL", `https://${host}`);'),
    silent("name built at run time", 'vi.stubEnv(`API_${kind}`, "https://users.test");'),
    silent("stub without a value", 'vi.stubEnv("API_URL");'),
    silent("variable that the config does not set", 'vi.stubEnv("OTHER_URL", "https://users.test");'),
    silent("variable that the config computes", 'vi.stubEnv("FROM_CODE", "https://users.test");'),
    ...["http://users.test", "https://users.test:4010", "https://reader:pw@users.test", "https://users.test/v2", "https://users.test//", "https://users.test?token=a", "https://users.test#a", "not-a-url"]
      .map((value) => silent(`${value} for an https origin`, `vi.stubEnv("API_URL", "${value}");`)),
    ...["true", "OFF", "yes", "", "3000", "15m", "key:pass", "noreply@users.test", "a,b", "https://users.test"]
      .map((value) => silent(`"${value}" for a word`, `vi.stubEnv("LEVEL", "${value}");`)),
    silent("word for an empty value", 'vi.stubEnv("EMPTY", "media");'),
    silent("word for a richer value", 'vi.stubEnv("MAIL", "media");'),
    silent("NODE_ENV", 'vi.stubEnv("NODE_ENV", "production");'),
    silent("APP_ENV", 'vi.stubEnv("APP_ENV", "production");'),
    silent("MODE", 'vi.stubEnv("MODE", "production");'),
    silent("TZ", 'vi.stubEnv("TZ", "GMT");'),
    silent("another vi method", 'vi.stubEnv("OTHER", "a"); vi.stubGlobal("API_URL", "https://users.test");'),
    { name: "file that is not a test", filename: join(dirname(withConfig(configured(ENV))), "tests/setup.ts"), code: HOISTED },
    { name: "generated test", filename: join(dirname(withConfig(configured(ENV))), "generated/user.test.ts"), code: HOISTED },
    silentIn("no config", testInProject({})),
    silentIn("config that does not parse", withConfig(`${configured(ENV)} }`)),
    silentIn("spread in env", withConfig(configured('env: { API_URL: "https://a.test", ...shared }'))),
    silentIn("computed key in env", withConfig(configured('env: { API_URL: "https://a.test", [key]: "b" }'))),
    silentIn("spread beside env", withConfig(configured(`${ENV}, ...shared`))),
    silentIn("spread beside test", withConfig(`export default { test: { ${ENV} }, ...shared };`)),
    silentIn("env from a variable", withConfig(`const env = { API_URL: "https://a.test" }; ${configured("env")}`)),
    silentIn("env changed later", withConfig(`const config = { test: { ${ENV} } }; config.test.env = {}; export default config;`)),
    silentIn("test replaced later", withConfig(`const config = { test: { ${ENV} } }; config.test = shared; export default config;`)),
    silentIn("test replaced when missing", withConfig(`const config = { test: { ${ENV} } }; config["test"] ??= shared; export default config;`)),
    silentIn("test extended later", withConfig(`const config = { test: { ${ENV} } }; Object.assign(config.test, shared); export default config;`)),
    silentIn("config that can be assigned again", withConfig(`let config = { test: { ${ENV} } }; export default config;`)),
    silentIn("config from another function", withConfig(`export default withDefaults({ test: { ${ENV} } });`)),
    silentIn("env of a project", withConfig(configured('projects: [{ extends: true, test: { env: { API_URL: "https://a.test" } } }]'))),
    silentIn("project without the shared settings", withConfig(configured(`${ENV}, projects: [{ extends: true }, { test: { name: "a" } }]`))),
    silentIn("project that extends another file", withConfig(configured(`${ENV}, projects: [{ extends: "./other.ts" }]`))),
    silentIn("project given as a folder", withConfig(configured(`${ENV}, projects: ["packages/*"]`))),
    silentIn("project with a spread", withConfig(configured(`${ENV}, projects: [{ extends: true, test: { ...shared } }]`))),
    silentIn("projects from a variable", withConfig(configured(`${ENV}, projects`))),
    silentIn("two configs", testInProject({ "vitest.config.ts": configured(ENV), "vitest.config.mts": configured(ENV) })),
    silentIn("workspace file", testInProject({ "vitest.config.ts": configured(ENV), "vitest.workspace.ts": "export default [];" })),
    silentIn("config named by a script", testInProject({ "vitest.config.ts": configured(ENV), "package.json": '{"scripts":{"test":"vitest --config other.ts"}}' })),
    silentIn("config of another package above", testInProject({ "vitest.config.ts": configured(ENV), "src/package.json": "{}" })),
    silentIn("vitest config hides the vite config", testInProject({ "vitest.config.ts": configured(""), "vite.config.ts": configured(ENV) })),
  ],
  invalid: [
    reported("module level", STUB),
    reported("vi.hoisted", `vi.hoisted(() => { ${STUB} });`),
    reported("vi.hoisted with a result", `const { load } = vi.hoisted(() => { ${STUB} return { load: vi.fn() }; });`),
    reported("awaited vi.hoisted", `const mocks = await vi.hoisted(async () => { ${STUB} return {}; });`),
    reported("beforeAll", `beforeAll(() => { ${STUB} });`),
    reported("beforeEach with a function expression", `beforeEach(function () { ${STUB} });`),
    reported("arrow without a block", 'beforeEach(() => vi.stubEnv("API_URL", "https://users.test"));'),
    reported("value only inside longer words", `${STUB} expect(url).toBe("https://myusers.test/users.tests");`),
    { name: "value only as a top-level domain", code: `${VI}vi.stubEnv("BUCKET", "test"); load("https://api.test", "vitest");`, errors: [report("BUCKET")] },
    { name: "same value for two variables", code: `${VI}vi.stubEnv("BUCKET", "media"); vi.stubEnv("LEVEL", "media");`, errors: [report("BUCKET"), report("LEVEL")] },
    reported("origin with a slash", 'vi.stubEnv("API_URL", "https://users.test/");'),
    { name: "global vi", code: STUB, errors: [report()] },
    {
      name: "two variables",
      code: `${VI}vi.hoisted(() => { ${STUB} vi.stubEnv("BUCKET", "test"); });`,
      errors: [report(), report("BUCKET")],
    },
    reportedIn("exported object", withConfig(`export default { test: { ${ENV} } };`)),
    reportedIn("exported constant with other changes", withConfig(`const config = defineConfig({ test: { ${ENV} } }); if (process.env["CI"] && "test" === mode) config.test.maxWorkers = 2; export default config;`)),
    reportedIn("projects with the shared settings", withConfig(configured(`${ENV}, projects: [{ extends: true, test: { name: "a" } }, { extends: true }]`))),
    reportedIn("vite config", testInProject({ "vite.config.ts": configured(ENV) })),
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-redundant-stub-env"])).resolves.toBeGreaterThan(0);
});
