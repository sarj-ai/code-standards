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
    { name: "stories", filename: "src/a.stories.tsx", code: "const a = ['gpt-5', 'gpt-5-mini'];" },
    { name: "mocks dir", filename: "src/mocks/models.ts", code: "const a = ['gpt-5', 'gpt-5-mini'];" },
    { name: "vite config", filename: "vite.config.ts", code: "const a = ['gpt-5', 'gpt-5-mini'];" },
    { name: "scripts dir", filename: "scripts/seed.ts", code: "const a = ['gpt-5', 'gpt-5-mini'];" },
    { name: "docs dir", filename: "docs/example.ts", code: "const a = ['gpt-5', 'gpt-5-mini'];" },
    { name: "ad slot names", code: "const a = ['gpt-ad-top', 'gpt-ad-side'];" },
    { name: "product names", code: "const a = ['claude-code', 'claude-desktop'];" },
    { name: "open-model names without a version", code: "const a = ['llama-index', 'mistral-common', 'qwen-code'];" },
    { name: "paths with a slash", code: "const a = ['src/gpt-5.ts', 'src/gpt-4.ts'];" },
    { name: "already reported by the render rule", filename: "src/a.tsx", languageOptions: { parserOptions: { lang: "tsx" as const } }, code: "const a = <b>{['gpt-5', 'gpt-4'].includes(model) && <i />}</b>;" },
    { name: "higher minimum", options: [{ minimumIds: 3 }], code: "const a = ['gpt-5', 'gpt-5-mini'];" },
  ],
  invalid: [
    { name: "two gpt ids", code: "const a = ['gpt-5', 'gpt-5-mini'];", errors: flagged },
    { name: "mixed providers", code: "const a = ['claude-3', 'gemini-2'];", errors: flagged },
    { name: "template literal", code: "const a = [`gpt-5`, `gpt-4`];", errors: flagged },
    { name: "as const", code: "const a = ['gpt-5', 'gemini-2'] as const;", errors: flagged },
    { name: "inside new Set", code: "const a = new Set(['gpt-5', 'claude-3']);", errors: flagged },
    { name: "argument", code: "use(['gpt-5', 'claude-3']);", errors: flagged },
    { name: "with unrelated members", code: "const a = ['auto', 'gpt-5', 'claude-3'];", errors: flagged },
    { name: "open-model ids", code: "const a = ['llama-3.3-70b-versatile', 'llama3-8b-8192'];", errors: flagged },
    { name: "mixed open-model families", code: "const a = ['deepseek-v4.1-flash', 'glm-5.3-flash', 'kimi-k3', 'qwen/qwen3.8-27b'];", errors: flagged },
    { name: "custom prefix", options: [{ prefixes: ["acme-"] }], code: "const a = ['acme-7b', 'acme-8x7b'];", errors: flagged },
    { name: "option objects", code: "const a = [{ value: 'gpt-5' }, { value: 'gpt-4' }];", errors: flagged },
    { name: "gateway ids", code: "const a = ['openai/gpt-5', 'anthropic/claude-3-5-sonnet'];", errors: flagged },
    { name: "moving aliases", code: "const a = ['gemini-flash-latest', 'gemini-pro-preview'];", errors: flagged },
    { name: "includes outside JSX", code: "const ok = ['gpt-5', 'gpt-4'].includes(model);", errors: flagged },
    { name: "minimum of one", options: [{ minimumIds: 1 }], code: "const a = ['gpt-5'];", errors: flagged },
    { name: "outside the allowed catalog", filename: "src/ui/picker.ts", options: [{ allowedPaths: ["src/catalog/**"] }], code: "const a = ['gpt-5', 'gpt-4'];", errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-hardcoded-model-id-list"])).resolves.toBeGreaterThan(0);
});
