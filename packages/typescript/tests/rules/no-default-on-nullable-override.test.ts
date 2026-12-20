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
    { name: "allowOverride flag", code: `${IMPORT}const S = z.object({ allowOverride: z.boolean().nullable().default(false) });` },
    { name: "allow_override flag", code: `${IMPORT}const S = z.object({ allow_override: z.boolean().nullish().default(false) });` },
    { name: "inherited flag", code: `${IMPORT}const S = z.object({ inheritedFromParent: z.boolean().nullable().default(false) });` },
    { name: "nullable element of an override list", code: `${IMPORT}const S = z.object({ timeoutOverride: z.array(z.number().nullable()).default([]) });` },
    { name: "union without null", code: `${IMPORT}const S = z.object({ timeoutOverride: z.union([z.string(), z.number()]).default(3) });` },
    { name: "preprocess without null", code: `${IMPORT}const S = z.object({ timeoutOverride: z.preprocess(trim, z.string()).default('a') });` },
    { name: "nested object of ordinary fields", code: `${IMPORT}const S = z.object({ settings: z.object({ credential: z.string().nullable().default(null) }) });` },
    { name: "custom names leave override alone", options: [{ overrideNames: "^custom$" }], code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().nullable().default(3) });` },
  ],
  invalid: [
    { name: "nullable then default", code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().nullable().default(3) });`, errors: flagged },
    { name: "default then nullable", code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().default(3).nullable() });`, errors: flagged },
    { name: "null default", code: `${IMPORT}const S = z.object({ item_override: z.string().nullable().default(null) });`, errors: flagged },
    { name: "inherit name", code: `${IMPORT}const S = z.object({ inheritFrom: z.string().nullable().default('a') });`, errors: flagged },
    { name: "variable name", code: `${IMPORT}const labelOverride = z.string().nullable().default('a');`, errors: flagged },
    { name: "quoted key", code: `${IMPORT}const S = z.object({ 'timeout_override': z.number().nullable().default(3) });`, errors: flagged },
    { name: "imported schema", code: `${IMPORT}const S = z.object({ override: Shared.nullable().default(null) });`, errors: flagged },
    { name: "refinements between", code: `${IMPORT}const S = z.object({ override: z.string().nullable().describe('x').default('a') });`, errors: flagged },
    { name: "namespace import", code: "import * as zod from 'zod';\nconst S = zod.object({ override: zod.string().nullable().default('a') });", errors: flagged },
    { name: "zod subpath import", code: "import { z } from 'zod/v4';\nconst S = z.object({ override: z.string().nullable().default('a') });", errors: flagged },
    { name: "assertion around the chain", code: `${IMPORT}const S = z.object({ override: (z.string().nullable() as any).default('a') });`, errors: flagged },
    { name: "nullish then default", code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().nullish().default(3) });`, errors: flagged },
    { name: "union with null", code: `${IMPORT}const S = z.object({ timeoutOverride: z.union([z.number(), z.null()]).default(3) });`, errors: flagged },
    { name: "or null", code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().or(z.null()).default(3) });`, errors: flagged },
    { name: "preprocess wrapper", code: `${IMPORT}const S = z.object({ timeoutOverride: z.preprocess(trim, z.string().nullable()).default('a') });`, errors: flagged },
    { name: "nested overrides object", code: `${IMPORT}const S = z.object({ overrides: z.object({ timeout: z.number().nullable().default(3) }) });`, errors: flagged },
    { name: "override schema name", code: `${IMPORT}const TimeoutOverrideSchema = z.object({ timeout: z.number().nullable().default(3) });`, errors: flagged },
    { name: "custom name", options: [{ overrideNames: "^custom$" }], code: `${IMPORT}const S = z.object({ custom: z.string().nullable().default('a') });`, errors: flagged },
    { name: "nullable then prefault", code: `${IMPORT}const S = z.object({ timeoutOverride: z.number().nullable().prefault(3) });`, errors: flagged },
    { name: "standalone z.prefault on nullable override", code: `${IMPORT}const S = z.object({ timeoutOverride: z.prefault(z.number().nullable(), 3) });`, errors: flagged },
    { name: "xor with null then default", code: `${IMPORT}const S = z.object({ timeoutOverride: z.xor([z.number(), z.null()]).default(3) });`, errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-default-on-nullable-override"])).resolves.toBeGreaterThan(0);
});
