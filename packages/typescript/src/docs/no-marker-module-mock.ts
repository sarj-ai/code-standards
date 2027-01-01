/** @fileoverview no-marker-module-mock — the documentation and executable examples of `@sarj/no-marker-module-mock`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_MARKER_MODULE_MOCK_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Map `server-only` and `client-only` to an empty module in the Vitest config instead of mocking them in each test file.",
  rationale:
    "`server-only` and `client-only` contain no behavior: they only throw when the wrong side of a Next.js app imports them. Vitest loads the throwing file of `server-only`, so each test of server code needs the same mock, and a new test fails until someone copies it. One alias in the Vitest config covers every test.",
  remediation:
    "For `server-only`, add `\"server-only\": fileURLToPath(new URL(\"empty.js\", import.meta.resolve(\"server-only\")))` to `resolve.alias` in the Vitest config, with `fileURLToPath` from `node:url`, then delete the mocks. `client-only` already loads its empty `index.js` in Vitest, so its mock can simply go; only a config that sets the `react-server` condition needs an alias to that file.",
  category: "testing",
  autofix: "none",
  limitations: [
    "Only files with a test name, such as `user.test.ts` or `user.spec.tsx`, are inspected. A mock in a setup file is accepted, because it is already in one place.",
    "The Vitest config is not read, so a mock is reported whether or not the alias exists. There is no autofix because a test of server code fails without the mock until the alias is there.",
    "Only `mock` and `doMock` of Vitest's `vi` with a fixed module name are reported. Jest is not covered.",
  ],
  examples: [
    {
      id: "accepts-no-mock",
      title: "The Vitest config maps the package, so the test needs no mock",
      outcome: "no-match",
      files: [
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
        {
          path: "user.test.ts",
          source: `import { expect, it } from "vitest";

import { displayName } from "./user";

it("joins the names", () => {
  expect(displayName({ first: "Ada", last: "Lovelace" })).toBe("Ada Lovelace");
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
