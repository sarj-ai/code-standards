import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-default-on-nullable-override.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noDefaultOnOverride" }];
const IMPORT = "import { z } from 'zod';\n";

ruleTester().run("no-default-on-nullable-override", rule, {
  valid: [
    { name: "nullish override", code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().nullish() });` },
    { name: "default on a non-nullable override", code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().default(3) });` },
    { name: "nullable default on an ordinary field", code: `${IMPORT}const S = z.object({ credential: z.string().nullable().default(null) });` },
    { name: "no zod import", code: "const S = x.object({ timeoutOverride: x.number().nullable().default(3) });" },
    { name: "optional override", code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().optional() });` },
    { name: "test file", filename: "src/a.test.ts", code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().nullable().default(3) });` },
    { name: "default of a plain call", code: `${IMPORT}const S = z.object({ override: build().default(3) });` },
    { name: "custom names leave override alone", options: [{ overrideNames: "^custom$" }], code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().nullable().default(3) });` },
  ],
  invalid: [
    { name: "nullable then default", code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().nullable().default(3) });`, errors: flagged },
    { name: "default then nullable", code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().default(3).nullable() });`, errors: flagged },
    { name: "null default", code: `${IMPORT}const S = z.object({ voice_override: z.string().nullable().default(null) });`, errors: flagged },
    { name: "inherit name", code: `${IMPORT}const S = z.object({ inheritFrom: z.string().nullable().default('a') });`, errors: flagged },
    { name: "variable name", code: `${IMPORT}const phraseOverride = z.string().nullable().default('a');`, errors: flagged },
    { name: "quoted key", code: `${IMPORT}const S = z.object({ 'timeout_override': z.number().nullable().default(3) });`, errors: flagged },
    { name: "imported schema", code: `${IMPORT}const S = z.object({ override: Shared.nullable().default(null) });`, errors: flagged },
    { name: "refinements between", code: `${IMPORT}const S = z.object({ override: z.string().nullable().describe('x').default('a') });`, errors: flagged },
    { name: "namespace import", code: "import * as zod from 'zod';\nconst S = zod.object({ override: zod.string().nullable().default('a') });", errors: flagged },
    { name: "zod subpath import", code: "import { z } from 'zod/v4';\nconst S = z.object({ override: z.string().nullable().default('a') });", errors: flagged },
    { name: "assertion around the chain", code: `${IMPORT}const S = z.object({ override: (z.string().nullable() as any).default('a') });`, errors: flagged },
    { name: "custom name", options: [{ overrideNames: "^custom$" }], code: `${IMPORT}const S = z.object({ custom: z.string().nullable().default('a') });`, errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-default-on-nullable-override"])).resolves.toBeGreaterThan(0);
});
