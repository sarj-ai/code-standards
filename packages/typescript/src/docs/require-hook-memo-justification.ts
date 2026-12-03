/** @fileoverview require-hook-memo-justification — the documentation and executable examples of `@sarj/require-hook-memo-justification`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_HOOK_MEMO_JUSTIFICATION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Require an adjacent justification comment on useMemo and useCallback.",
  rationale:
    "Memoization adds dependency bookkeeping and the risk of a stale value, and it is usually unnecessary. Naming the measured cost or the reference-equality need next to the hook lets a reviewer judge it and lets the next reader remove it when the need goes away.",
  remediation: "Compute the value directly or on the server; if the memo is needed, add a comment on the line above that states why (profiling result, reference equality).",
  category: "maintainability",
  requiresTypeInformation: false,
  limitations: [
    "Only `useMemo` and `useCallback` imported from `react` (named, aliased, default or namespace) are checked.",
    "The justification is a comment ending on the line above the statement, before the first argument, or on the call's first line, matching `marker` (default words: profiling, referential or reference equality, stable identity, identity, `memo:`, `why:`). Comments elsewhere in the callback do not count.",
  ],
  examples: [
    {
      id: "justified-memo",
      title: "Reference equality is stated",
      outcome: "no-match",
      files: [{
        path: "src/panel.tsx",
        source: "import { useCallback } from \"react\";\n\nexport function Panel({ onSave }: { onSave: (value: string) => void }) {\n  // Reference equality: the memoized child compares this callback.\n  const save = useCallback((value: string) => onSave(value), [onSave]);\n  return <Child onSave={save} />;\n}\n",
      }],
      focusPath: "src/panel.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unexplained-memo",
      title: "Memo without a reason",
      outcome: "match",
      files: [{
        path: "src/panel.tsx",
        source: "import { useMemo } from \"react\";\n\nexport function Panel({ items }: { items: number[] }) {\n  const total = useMemo(() => items.reduce((sum, item) => sum + item, 0), [items]);\n  return <p>{total}</p>;\n}\n",
      }],
      focusPath: "src/panel.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
