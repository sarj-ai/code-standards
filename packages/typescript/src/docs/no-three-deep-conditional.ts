/** @fileoverview no-three-deep-conditional — Examples of selecting a view with early returns. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_THREE_DEEP_CONDITIONAL_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use early returns when three nested ternaries choose between blocks of JSX.",
  rationale: "When a loading view, an error and an empty state share one expression, readers must pair each colon with a distant question mark to see which state wins.",
  remediation: "Keep the checks in order and return each view beside its condition. For part of a page, use a small render helper. Keep hooks unconditional and evaluate each branch only when selected.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Reports once per chain of at least three nested choices with at least two JSX elements or fragments containing content. Self-closing elements, empty tags and comments do not count as content.",
    "Only result branches join a chain. Conditions, JSX children, props and call arguments start separate expressions. Tests, fixtures, stories, docs directories and generated files are skipped.",
  ],
  examples: [
    {
      id: "nested-views",
      scenarioId: "inbox",
      title: "Four inbox states share one expression",
      outcome: "match",
      files: [{
        path: "src/inbox.tsx",
        source: `function Inbox({ loading, error, count }: { loading: boolean, error: boolean, count: number }) {
  return loading ? <p>Loading…</p> : error ? <p>Try again</p> : count === 0 ? <p>No messages</p> : <p>{count} messages</p>;
}
`,
      }],
      focusPath: "src/inbox.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "early-returns",
      scenarioId: "inbox",
      title: "The first matching state returns its view",
      outcome: "no-match",
      files: [{
        path: "src/inbox.tsx",
        source: `function Inbox({ loading, error, count }: { loading: boolean, error: boolean, count: number }) {
  if (loading) return <p>Loading…</p>;
  if (error) return <p>Try again</p>;
  if (count === 0) return <p>No messages</p>;
  return <p>{count} messages</p>;
}
`,
      }],
      focusPath: "src/inbox.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
