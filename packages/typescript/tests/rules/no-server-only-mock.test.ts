import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-server-only-mock.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const VI = 'import { vi } from "vitest"; ';
const MOCK = `${VI}vi.mock("server-only", () => ({}));`;
const silent = (name: string, code: string) => ({ name, code: VI + code });
const silentIn = (filename: string) => ({ name: filename, filename, code: MOCK });
const errors = [{ messageId: "noServerOnlyMock" as const }];
const reported = (name: string, code: string) => ({ name, code: VI + code, errors });

ruleTester().run("no-server-only-mock", rule, withDefaults({ filename: "src/user.test.ts" }, {
  valid: [
    silentIn("vitest.setup.ts"),
    silentIn("vitest.setup.integration.ts"),
    silentIn("vitest.setup-test.ts"),
    silentIn("setup-e2e.ts"),
    silentIn("tests/setup.ts"),
    silentIn("src/user.ts"),
    silentIn("src/generated/user.test.ts"),
    silent("unmock", 'vi.unmock("server-only");'),
    silent("local object named vi", 'function run(vi) { vi.mock("server-only"); }'),
    { name: "vi from another package", code: 'import { vi } from "./vi"; vi.mock("server-only");' },
    silent("client-only", 'vi.mock("client-only", () => ({}));'),
    silent("longer package name", 'vi.mock("server-only-context");'),
    silent("path inside the package", 'vi.mock("server-only/empty.js");'),
    silent("relative module", 'vi.mock(import("./server-only"));'),
    silent("name built at run time", "vi.mock(`${side}-only`);"),
    silent("no argument", "vi.mock();"),
    silent("factory that throws", 'vi.mock("server-only", () => { throw new Error("client"); });'),
    silent("factory that records", 'vi.mock("server-only", () => { loaded(); return {}; });'),
    silent("factory that returns nothing", 'vi.mock("server-only", () => { return; });'),
    silent("factory with a member", 'vi.mock("server-only", () => ({ marker: true }));'),
    silent("factory from a variable", 'vi.mock("server-only", factory);'),
    silent("factory built by a helper", 'vi.mock("server-only", record(() => ({})));'),
    silent("vi.fn without an implementation", 'vi.mock("server-only", vi.fn());'),
    silent("options instead of a factory", 'vi.mock("server-only", { spy: true });'),
    { name: "jest", code: 'jest.mock("server-only", () => ({}));' },
  ],
  invalid: [
    { name: "empty object", code: MOCK, errors },
    reported("doMock", 'vi.doMock("server-only", () => ({}));'),
    reported("no factory", 'vi.mock("server-only");'),
    reported("factory with a block", 'vi.mock("server-only", () => { return {}; });'),
    reported("async factory", 'vi.mock("server-only", async () => ({}));'),
    reported("function expression", 'vi.mock("server-only", function () { return {}; });'),
    reported("vi.fn factory", 'vi.mock("server-only", vi.fn(() => ({})));'),
    reported("template", "vi.mock(`server-only`, () => ({}));"),
    reported("import expression", 'vi.mock(import("server-only"), () => ({}));'),
    { name: "global vi", code: 'vi.mock("server-only", () => ({}));', errors },
    { name: "aliased vi", code: 'import { vi as vitest } from "vitest"; vitest.mock("server-only", () => ({}));', errors },
    { name: "test of a setup page", code: MOCK, filename: "tests/account-setup.spec.tsx", errors },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-server-only-mock"])).resolves.toBeGreaterThan(0);
});
