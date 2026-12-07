/** @fileoverview require-each-title-placeholder — documentation and executable examples for identifiable Vitest cases. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_EACH_TITLE_PLACEHOLDER_DOCUMENTATION = {
  summary: "Include a case placeholder in static Vitest table titles.",
  rationale: "A shared title without a case value gives every row the same name, so a failure cannot identify its input.",
  remediation: "Name each row and include its name in the title with $name, or use a positional format placeholder for meaningful scalar inputs.",
  category: "testing",
  defaultLevel: "warning",
  limitations: ["Checks proven Vitest each and for calls with a static title and at least two positions in an inline array table. Dynamic or tagged-template tables, single-row tables and other frameworks are excluded. The rule checks placeholder syntax without proving that row values are distinct."],
  examples: [
    { id: "duplicate-case-titles", title: "The same title is reported for every row", outcome: "match", files: [{ path: "parser.test.ts", source: "import { it } from 'vitest'; it.each([{ input: '1' }, { input: '2' }])('parses the input', ({ input }) => parse(input));" }], focusPath: "parser.test.ts", expectedCount: 1, public: true },
    { id: "named-case-titles", title: "Show the row name in the test result", outcome: "no-match", files: [{ path: "parser.test.ts", source: "import { it } from 'vitest'; it.each([{ name: 'one', input: '1' }, { name: 'two', input: '2' }])('parses $name', ({ input }) => parse(input));" }], focusPath: "parser.test.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
