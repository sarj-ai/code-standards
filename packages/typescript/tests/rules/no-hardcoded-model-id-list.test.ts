import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-hardcoded-model-id-list.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noModelIdList" }];

ruleTester().run("no-hardcoded-model-id-list", rule, {
  valid: [
    { name: "the bare prefixes", code: "const a = ['gpt-', 'claude-', 'gemini-'];" },
    { name: "variables", code: "const a = [first, second];" },
    { name: "single id", code: "const a = ['gpt-5'];" },
    { name: "unrelated strings", code: "const a = ['alpha', 'beta'];" },
    { name: "prefix inside a word", code: "const a = ['my-gpt-5', 'x-claude-1'];" },
    { name: "spread elements", code: "const a = [...ids, 'gpt-5'];" },
    { name: "one id among others", code: "const a = ['gpt-5', 'alpha', 'beta'];" },
    { name: "test file", filename: "src/a.test.ts", code: "const a = ['gpt-5', 'gpt-5-mini'];" },
    { name: "allowed catalog", filename: "src/catalog/models.ts", options: [{ allowedPaths: ["src/catalog/**"] }], code: "const a = ['gpt-5', 'gpt-5-mini'];" },
    { name: "object values", code: "const a = { a: 'gpt-5', b: 'gpt-5-mini' };" },
    { name: "higher minimum", options: [{ minimumIds: 3 }], code: "const a = ['gpt-5', 'gpt-5-mini'];" },
  ],
  invalid: [
    { name: "two gpt ids", code: "const a = ['gpt-5', 'gpt-5-mini'];", errors: flagged },
    { name: "mixed providers", code: "const a = ['claude-x', 'gemini-y'];", errors: flagged },
    { name: "template literal", code: "const a = [`gpt-5`, `gpt-4`];", errors: flagged },
    { name: "as const", code: "const a = ['gpt-5', 'gemini-2'] as const;", errors: flagged },
    { name: "inside new Set", code: "const a = new Set(['gpt-5', 'claude-3']);", errors: flagged },
    { name: "argument", code: "use(['gpt-5', 'claude-3']);", errors: flagged },
    { name: "with unrelated members", code: "const a = ['auto', 'gpt-5', 'claude-3'];", errors: flagged },
    { name: "custom prefix", options: [{ prefixes: ["mistral-"] }], code: "const a = ['mistral-a', 'mistral-b'];", errors: flagged },
    { name: "minimum of one", options: [{ minimumIds: 1 }], code: "const a = ['gpt-5'];", errors: flagged },
    { name: "outside the allowed catalog", filename: "src/ui/picker.ts", options: [{ allowedPaths: ["src/catalog/**"] }], code: "const a = ['gpt-5', 'gpt-4'];", errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-hardcoded-model-id-list"])).resolves.toBeGreaterThan(0);
});
