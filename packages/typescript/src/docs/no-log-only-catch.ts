/** @fileoverview no-log-only-catch — the documentation and executable examples of `@sarj/no-log-only-catch`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_LOG_ONLY_CATCH_DOCUMENTATION = {
  summary: "Disallow `catch` clauses that only log (or silently do nothing) and then swallow the error; rethrow or handle it instead.",
  rationale: "Swallowing an exception after logging lets execution continue as if the operation succeeded.",
  remediation: "Recover in the catch or let the caller handle the failure. If the caller reports it, avoid a second log in the catch.",
  category: "correctness",
  limitations: ["Documented intentional ignores, tests, and catches with observable recovery are excluded."],
  examples: [
    {
      id: "fallback-view",
      title: "Show the data as a table when the chart fails",
      outcome: "no-match",
      files: [{
        path: "src/task.ts",
        source: `export function showReport(drawChart: () => void, showTable: () => void): void {
  try {
    drawChart();
  } catch {
    showTable();
  }
}
`,
      }],
      focusPath: "src/task.ts",
      expectedCount: 0,
      public: true,
    },
    { id: "log-and-swallow", title: "Do not only log a failure", outcome: "match", files: [{ path: "src/task.ts", source: "try { drawChart(); } catch { console.error('Chart failed'); }" }], focusPath: "src/task.ts", expectedCount: 1, public: true },
  ],
} as const satisfies RuleDocumentation;
