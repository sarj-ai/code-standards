/** @fileoverview no-server-only-mock — the documentation and executable examples of `@sarj/no-server-only-mock`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SERVER_ONLY_MOCK_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Map `server-only` to its empty module in the Vitest config instead of mocking it in each test file.",
  rationale:
    "`server-only` contains no behavior: it only throws when client code of a Next.js app imports it. Vitest loads the throwing file, so each test of server code needs the same mock, and a new test fails until someone copies it. One alias in the Vitest config covers every test.",
  remediation:
    "Add `\"server-only\": fileURLToPath(new URL(\"empty.js\", import.meta.resolve(\"server-only\")))` to `resolve.alias` in the Vitest config, with `fileURLToPath` from `node:url`, then delete the mocks. A project with a config file of its own, or without `extends: true`, does not inherit the alias: add it there too.",
  category: "testing",
  autofix: "none",
  limitations: [
    "Only files that Vitest runs by default, such as `user.test.ts` or `user.spec.tsx`, are inspected. A mock in a setup file is accepted, because it is already in one place.",
    "Only an empty stub is reported: `vi.mock` or `vi.doMock` without a factory, or with one that just returns `{}`. A factory that throws, records or comes from a variable may test the marker itself.",
    "The Vitest config is not read, so a mock is reported whether or not the alias exists. There is no autofix because a test of server code fails without the mock until the alias is there.",
    "Jest is not covered, and neither is `client-only`, which is already empty in Vitest.",
  ],
  examples: [
    {
      id: "accepts-no-mock",
      title: "The Vitest config maps the package, so the test needs no mock",
      outcome: "no-match",
      files: [
        {
          path: "user.test.ts",
          source: `import { expect, it } from "vitest";

import { displayName } from "./user";

it("joins the names", () => {
  expect(displayName({ first: "Ada", last: "Lovelace" })).toBe("Ada Lovelace");
});
`,
        },
        {
          path: "vitest.config.ts",
          source: `import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  resolve: {
    alias: {
      "server-only": fileURLToPath(new URL("empty.js", import.meta.resolve("server-only"))),
    },
  },
});
`,
        },
      ],
      focusPath: "user.test.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-mock-in-test",
      title: "The test file repeats the mock",
      outcome: "match",
      files: [
        {
          path: "user.test.ts",
          source: `import { expect, it, vi } from "vitest";

import { displayName } from "./user";

vi.mock("server-only", () => ({}));

it("joins the names", () => {
  expect(displayName({ first: "Ada", last: "Lovelace" })).toBe("Ada Lovelace");
});
`,
        },
      ],
      focusPath: "user.test.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
