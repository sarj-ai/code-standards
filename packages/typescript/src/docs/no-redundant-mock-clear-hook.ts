/** @fileoverview no-redundant-mock-clear-hook — the documentation and executable examples of `@sarj/no-redundant-mock-clear-hook`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_REDUNDANT_MOCK_CLEAR_HOOK_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Leave out mock clearing that Vitest already does before each test.",
  rationale:
    "Vitest 5 turned `clearMocks` on by default: it empties the recorded calls of every mock before each test and ahead of the `beforeEach` hooks. A hook that only calls `vi.clearAllMocks()` or `mock.mockClear()` does the same work again, costs each test file several lines, and suggests to the reader that files without it leak calls.",
  remediation:
    "Delete the call, and the hook when nothing else is left in it. Keep `vi.clearAllMocks()` inside a test when it separates two phases. A mock whose implementation changes between tests needs `mockReset`, which `clearMocks` does not do. The fix removes the call, an emptied hook, and the Vitest imports only they used; it leaves code with comments alone.",
  category: "testing",
  autofix: "safe",
  limitations: [
    "Reported only for Vitest 5 or newer, as the closest package.json that names `vitest` says, or the installed version when that file gives no plain range. A project is skipped when a file of its configuration mentions `clearMocks` other than as `true`, except in a comment on a line of its own. Read are the `vite` and `vitest` files in the test's folder and above it, the file that a `vitest --config` script in a `package.json` there names, and the files that these name by a relative path. A setting from a shared package, an import alias, a project given as a glob or folder, a path built from parts, a path without `./` or a file extension, a path relative to `--root`, or a path in a configuration file outside the project's root folder is not seen: turn the rule off there.",
    "In `beforeEach`, a clear is reported only if nothing in front of it, in that hook or in an earlier one of the same file, could have called a mock. Hooks in setup files or registered by an imported helper are not seen.",
    "In `afterEach`, a clear is reported only if the teardown of the file reads no mock calls and calls nothing but Vitest, imported packages and globals. `beforeAll` hooks must keep to the same, and no setup hook may return a teardown.",
    "A file whose `vi.setConfig` sets or may set `clearMocks`, or with `aroundEach`, `aroundAll`, `onTestFinished`, `onTestFailed` or an extended test, or with a `test`, `it` or `pageTest` from another module than `vitest`, is not inspected.",
    "A `mockClear` receiver must come from `vi.fn`, `vi.spyOn` or `vi.hoisted` in the file, or from a module that the file mocks with `vi.mock`. Mocks of other libraries are not cleared by Vitest.",
    "The fix is withheld next to comments, for a hook with a timeout or without braces around it, where lines without semicolons would join, and where the Vitest import cannot be shortened.",
    "Only calls that stand directly in the hook's body are inspected, not those in a branch or a helper.",
  ],
  examples: [
    {
      id: "accepts-setup-only",
      title: "The hook sets the state a test starts from",
      outcome: "no-match",
      files: [
        { path: "package.json", source: "{\"private\":true,\"devDependencies\":{\"vitest\":\"^5.1.2\"}}" },
        {
          path: "save.test.ts",
          source: `import { beforeEach, expect, it, vi } from "vitest";

const save = vi.fn();

beforeEach(() => {
  save.mockResolvedValue("saved");
});

it("saves once", async () => {
  await expect(save("draft")).resolves.toBe("saved");
  expect(save).toHaveBeenCalledExactlyOnceWith("draft");
});
`,
        },
      ],
      focusPath: "save.test.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-second-clear",
      title: "The hook clears what Vitest has already cleared",
      outcome: "match",
      files: [
        { path: "package.json", source: "{\"private\":true,\"devDependencies\":{\"vitest\":\"^5.1.2\"}}" },
        {
          path: "save.test.ts",
          source: `import { beforeEach, expect, it, vi } from "vitest";

const save = vi.fn();

beforeEach(() => {
  vi.clearAllMocks();
});

it("saves once", () => {
  save("draft");
  expect(save).toHaveBeenCalledExactlyOnceWith("draft");
});
`,
        },
      ],
      fixedFiles: [{
        path: "save.test.ts",
        source: `import { expect, it, vi } from "vitest";

const save = vi.fn();

it("saves once", () => {
  save("draft");
  expect(save).toHaveBeenCalledExactlyOnceWith("draft");
});
`,
      }],
      focusPath: "save.test.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
