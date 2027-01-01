/** @fileoverview no-redundant-stub-env — the documentation and executable examples of `@sarj/no-redundant-stub-env`. */

import type { RuleDocumentation } from "../documentation.js";

const CONFIG = `import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    env: { API_URL: "https://api.example.test" },
  },
});
`;

export const NO_REDUNDANT_STUB_ENV_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Leave out a file-wide `vi.stubEnv` when the Vitest config already sets the variable and the test does not use the value.",
  rationale:
    "Settings that are checked at import time fail to load without their variables, so test files stub them with made-up values. Once `test.env` in the Vitest config sets such a variable, the stub does nothing for the test, and a reader has to find out whether its value matters.",
  remediation:
    "Delete the stub, and the `vi.hoisted` or hook around it when nothing else is left there. Keep a stub whose value the test depends on, and write that value in the assertion or request handler that needs it.",
  category: "testing",
  autofix: "none",
  limitations: [
    "Only `vi.stubEnv` in a file that Vitest runs by default, such as `user.test.ts`, is reported, at the top level or directly in the callback of a top-level `vi.hoisted`, `beforeAll` or `beforeEach`.",
    "The stubbed value must be a placeholder: an `http` or `https` origin without a port, path or credentials, or a plain word such as `test-bucket`. The config must set the variable to a value of the same kind. `APP_ENV`, `MODE`, `NODE_ENV`, `TZ` and flags such as `true` or `off` are never reported.",
    "A stub is left alone when the file mentions `process.env`, `import.meta.env` or the variable again, or has the host or word in another string, template, JSX text, regular expression or object key. Values of other `vi.stubEnv` calls do not count.",
    "A value that selects a behavior, such as `s3`, cannot be told from a placeholder, and a value used only indirectly, such as a signing key, a part of the word or host, a member name, or a value in an imported helper or snapshot, is not seen. Neither is an `env` object taken from `node:process`. Keep such a stub with a disable comment that says so.",
    "A setup file that stubs the variable again is not seen: there, the test's stub may still be needed.",
    "The variable must be set in `test.env` of the closest package's only `vitest.config` or `vite.config` file, in an object passed to `defineConfig` or exported directly. Nothing is reported when that config uses a spread or computed key next to it, mentions another `env`, assigns to `test` or calls `Object.assign`, has a project without `extends: true`, or when a `package.json` script names a config file.",
  ],
  examples: [
    {
      id: "accepts-used-value",
      title: "The test checks the stubbed value",
      outcome: "no-match",
      files: [
        {
          path: "client.test.ts",
          source: `import { expect, it, vi } from "vitest";

vi.hoisted(() => {
  vi.stubEnv("API_URL", "https://eu.example.test");
});

import { userUrl } from "./client";

it("uses the configured host", () => {
  expect(userUrl("ada")).toBe("https://eu.example.test/users/ada");
});
`,
        },
        { path: "package.json", source: "{\"private\":true}" },
        { path: "vitest.config.ts", source: CONFIG },
      ],
      focusPath: "client.test.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-unused-value",
      title: "The config sets the variable and the test never uses the value",
      outcome: "match",
      files: [
        {
          path: "name.test.ts",
          source: `import { expect, it, vi } from "vitest";

vi.hoisted(() => {
  vi.stubEnv("API_URL", "https://names.test");
});

import { displayName } from "./name";

it("joins the names", () => {
  expect(displayName({ first: "Ada", last: "Lovelace" })).toBe("Ada Lovelace");
});
`,
        },
        { path: "package.json", source: "{\"private\":true}" },
        { path: "vitest.config.ts", source: CONFIG },
      ],
      focusPath: "name.test.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
