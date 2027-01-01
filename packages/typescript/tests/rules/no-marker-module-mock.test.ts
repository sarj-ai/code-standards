import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-marker-module-mock.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const VI = 'import { vi } from "vitest"; ';
const MOCK = `${VI}vi.mock("server-only", () => ({}));`;
const report = (module = "server-only") => [{ messageId: "noMarkerModuleMock" as const, data: { module } }];

ruleTester().run("no-marker-module-mock", rule, withDefaults({ filename: "src/user.test.ts" }, {
  valid: [
    { name: "setup file", code: MOCK, filename: "vitest.setup.ts" },
    { name: "setup file in a test folder", code: MOCK, filename: "tests/setup.ts" },
    { name: "production file", code: MOCK, filename: "src/user.ts" },
    { name: "generated test", code: MOCK, filename: "src/generated/user.test.ts" },
    { name: "unmock", code: `${VI}vi.unmock("server-only");` },
    { name: "importActual", code: `${VI}await vi.importActual("server-only");` },
    { name: "local object named vi", code: 'const vi = { mock() {} }; vi.mock("server-only");' },
    { name: "vi from another package", code: 'import { vi } from "./vi"; vi.mock("server-only");' },
    { name: "another package", code: `${VI}vi.mock("next/headers", () => ({}));` },
    { name: "longer package name", code: `${VI}vi.mock("server-only-context");` },
    { name: "path inside the package", code: `${VI}vi.mock("server-only/empty.js");` },
    { name: "relative module", code: `${VI}vi.mock(import("./server-only"));` },
    { name: "name built at run time", code: `${VI}vi.mock(\`\${side}-only\`);` },
    { name: "no argument", code: `${VI}vi.mock();` },
    { name: "jest", code: 'jest.mock("server-only", () => ({}));' },
    { name: "plain import", code: 'import "server-only";' },
  ],
  invalid: [
    { name: "empty object", code: MOCK, errors: report() },
    { name: "client-only", code: `${VI}vi.mock("client-only", () => ({}));`, errors: report("client-only") },
    { name: "doMock", code: `${VI}vi.doMock("server-only", () => ({}));`, errors: report() },
    { name: "no factory", code: `${VI}vi.mock("server-only");`, errors: report() },
    { name: "factory with a block", code: `${VI}vi.mock("server-only", () => { return {}; });`, errors: report() },
    { name: "async factory", code: `${VI}vi.mock("server-only", async () => ({}));`, errors: report() },
    { name: "vi.fn factory", code: `${VI}vi.mock("server-only", vi.fn());`, errors: report() },
    { name: "template", code: `${VI}vi.mock(\`server-only\`, () => ({}));`, errors: report() },
    { name: "import expression", code: `${VI}vi.mock(import("server-only"), () => ({}));`, errors: report() },
    { name: "global vi", code: 'vi.mock("server-only", () => ({}));', errors: report() },
    { name: "aliased vi", code: 'import { vi as vitest } from "vitest"; vitest.mock("server-only", () => ({}));', errors: report() },
    { name: "spec file", code: MOCK, filename: "tests/user.spec.tsx", errors: report() },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-marker-module-mock"])).resolves.toBeGreaterThan(0);
});
