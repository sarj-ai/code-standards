import rule from "../../src/rules/fakes-in-shared-location.js";
import { ruleTester } from "./_tester.js";

const FILE = "calls.test.ts";
const CLASSIFIER = "import { vi as mocks } from 'vitest'; class FakeApiError extends Error {} mocks.mock('sdk', () => ({ isApiError: (error: unknown) => error instanceof FakeApiError }));";

ruleTester().run("fakes-in-shared-location", rule, {
  valid: [
    { name: "owned by shared support", filename: "tests/test-support/api-errors.test.ts", code: CLASSIFIER },
    { name: "scenario-local classifier", filename: FILE, code: "class FakeApiError extends Error {} const matches = error instanceof FakeApiError;" },
    { name: "declared only inside factory", filename: FILE, code: "vi.mock('sdk', () => { class FakeApiError extends Error {} return { isApiError: error => error instanceof FakeApiError }; });" },
  ],
  invalid: [
    { name: "module classifier for a local fake class", filename: FILE, code: CLASSIFIER, errors: [{ messageId: "sharedFake" }] },
  ],
});
