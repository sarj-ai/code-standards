import rule from "../../src/rules/prefer-stub-env-in-tests.js";
import { ruleTester } from "./_tester.js";

const FILE = "config.test.ts";
const VITEST = "import { test, vi } from 'vitest'; ";

ruleTester().run("prefer-stub-env-in-tests", rule, {
  valid: [
    { name: "framework stub", filename: FILE, code: VITEST + "vi.stubEnv('TOKEN', undefined);" },
    { name: "process read", filename: FILE, code: VITEST + "check(process.env.TOKEN);" },
    { name: "different runner", filename: FILE, code: "import { test } from 'node:test'; process.env.TOKEN = 'value';" },
    { name: "shadowed process name", filename: FILE, code: VITEST + "function set(process: Local) { process.env.TOKEN = 'value'; }" },
  ],
  invalid: [
    { name: "global environment entry", filename: FILE, code: VITEST + "process.env.TOKEN = 'value';", errors: [{ messageId: "stubEnv" }] },
    { name: "deleted imported environment entry", filename: FILE, code: VITEST + "import { env as environment } from 'node:process'; delete environment[key];", errors: [{ messageId: "stubEnv" }] },
    { name: "aliased process namespace", filename: FILE, code: VITEST + "import * as proc from 'node:process'; proc.env.TOKEN ??= fallback;", errors: [{ messageId: "stubEnv" }] },
  ],
});
