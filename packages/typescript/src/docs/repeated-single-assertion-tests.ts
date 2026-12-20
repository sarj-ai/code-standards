/** @fileoverview repeated-single-assertion-tests — the documentation and executable examples of `@sarj/repeated-single-assertion-tests`. */

import type { RuleDocumentation } from "../documentation.js";

export const REPEATED_SINGLE_ASSERTION_TESTS_DOCUMENTATION = {
  summary: "Consolidate three or more consecutive single-assertion Vitest cases with matching static call shapes.",
  rationale: "Repeated test declarations obscure the changing input and expectation, and the copied assertion scaffolding grows independently.",
  remediation: "Use a named it.each or test.each table that preserves every original title, input and expected result. Retain separate tests when their setup or collection contracts differ.",
  category: "testing",
  defaultLevel: "warning",
  requiresTypeInformation: false,
  runtimeImports: ["vitest"],
  filePatterns: ["**/*.test.*", "**/*.spec.*", "**/tests/**", "**/__tests__/**"],
  limitations: [
    "Only consecutive sibling calls to directly imported Vitest it/test with distinct literal titles, synchronous parameterless arrow bodies and a single direct static-input equality assertion of the same shape are checked.",
    "Reports every case after the first in a matching run, so adding another redundant declaration increases the finding count. Different call or matcher shapes, callback fixtures, modifiers, dynamic inputs, comments inside the group, distinct scopes and already parameterized tests are excluded.",
    "Collection hooks and TypeScript contextual types can depend on the original test declarations, so review the table rewrite and verify that the test runner preserves cases and titles. There is no unattended autofix.",
  ],
  examples: [
    {
      id: "named-table", title: "Preserve the original case names", outcome: "no-match",
      files: [{ path: "src/parser.test.ts", source: "import { it, expect } from 'vitest';\nit.each([['empty', '', 0], ['one', 'a', 1], ['two', 'ab', 2]])('%s', (_name, input, expected) => { expect(parse(input)).toBe(expected); });" }],
      focusPath: "src/parser.test.ts", expectedCount: 0, public: true,
    },
    {
      id: "repeated-declarations", title: "One assertion repeats with literal inputs", outcome: "match",
      files: [{ path: "src/parser.test.ts", source: "import { it, expect } from 'vitest';\nit('empty', () => { expect(parse('')).toBe(0); });\nit('one', () => { expect(parse('a')).toBe(1); });\nit('two', () => { expect(parse('ab')).toBe(2); });" }],
      focusPath: "src/parser.test.ts", expectedCount: 2, public: true,
    },
  ],
} as const satisfies RuleDocumentation;
