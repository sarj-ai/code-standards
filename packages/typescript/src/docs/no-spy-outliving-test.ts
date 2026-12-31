/** @fileoverview no-spy-outliving-test — the documentation and executable examples of `@sarj/no-spy-outliving-test`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SPY_OUTLIVING_TEST_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Restore a faked method when the test that fakes it ends.",
  rationale:
    "`vi.spyOn(services.user, \"me\").mockResolvedValue(user)` replaces the method on an object that all tests of the file share. Between tests Vitest at most clears recorded calls, so later tests call the fake too. They then pass or fail depending on which tests ran before them.",
  remediation:
    "Declare the spy with `using` in the test's own block: `using getUser = vi.spyOn(services.user, \"me\").mockResolvedValue(user);`. The original is back when the block ends, also after a failure. Start the name with an underscore if nothing reads it. Await the test's work instead of returning its promise, or the block ends too early. If most tests of a project need this, set `restoreMocks: true` in its Vitest configuration instead.",
  category: "testing",
  autofix: "suggestion",
  limitations: [
    "Reported for Vitest 4 or newer, as the closest package.json that names `vitest` says, or the installed version when that file gives no plain range.",
    "A project is skipped when its Vitest configuration, or a file that it names by a relative path, sets `restoreMocks` or `mockReset`, or restores or resets all mocks other than in a top-level `beforeAll(() => {` or `afterAll(() => {` block with indented lines. Command-line options, settings from a shared package and paths built from parts are not seen: turn the rule off there.",
    "A file is not inspected when code outside its tests restores or resets all mocks, other than in a top-level `beforeAll` or `afterAll`, or when it sets `restoreMocks` or `mockReset` with `vi.setConfig`. A cleanup hook that an imported helper registers is not seen.",
    "Only spies made directly in a test's callback are reported, and only when a later test of the file, or another run of the same test, can meet the fake. Spies in helpers and nested callbacks, and permanent fakes set on a spy from outside the test, are left alone. Concurrent tests share the fake while they overlap, and `using` does not change that.",
    "A target is left alone when it is declared in a test, suite, loop or function, a call returns it, the file assigns its variable again or code outside the tests assigns a property on the way to it, mocks its module or stubs it as a global. So is a timer or `Date` in a file with fake timers, and a method that code outside the tests spies, reads or restores under the name that the test uses.",
    "A hook that restores the method by another route isn't recognised: `vi.mocked` on the parent object, a cast, `window.fetch` for `globalThis.fetch`, `Object.defineProperty`, `Object.assign` or replacing a list element.",
    "A default that an imported helper or setup file sets, or that is set through another name for the target, is not seen, and `using` drops it.",
    "The suggestion is no autofix, because work that runs after the test's block, such as unmounting in `afterEach` or a late timer, then calls the original. Where that matters, write `onTestFinished(() => { spy.mockRestore(); });`, which runs after `afterEach`. No suggestion is given for a spy in a nested block, in a test that returns a value without awaiting it, and where the name is taken, also by another suggestion in the test.",
  ],
  examples: [
    {
      id: "accepts-using",
      title: "The original is back when the test ends",
      outcome: "no-match",
      files: [
        { path: "package.json", source: "{\"private\":true,\"devDependencies\":{\"vitest\":\"^5.1.2\"}}" },
        {
          path: "welcome.test.ts",
          source: `import { expect, it, vi } from "vitest";

import { greeting, users } from "./greeting";

it("greets the user", () => {
  using _current = vi.spyOn(users, "current").mockReturnValue("Ada");
  expect(greeting()).toBe("Hello Ada");
});

it("greets a guest", () => {
  expect(greeting()).toBe("Hello guest");
});
`,
        },
      ],
      focusPath: "welcome.test.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-fake-left-behind",
      title: "The second test still gets the fake user",
      outcome: "match",
      files: [
        { path: "package.json", source: "{\"private\":true,\"devDependencies\":{\"vitest\":\"^5.1.2\"}}" },
        {
          path: "welcome.test.ts",
          source: `import { expect, it, vi } from "vitest";

import { greeting, users } from "./greeting";

it("greets the user", () => {
  vi.spyOn(users, "current").mockReturnValue("Ada");
  expect(greeting()).toBe("Hello Ada");
});

it("greets a guest", () => {
  expect(greeting()).toBe("Hello guest");
});
`,
        },
      ],
      focusPath: "welcome.test.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
