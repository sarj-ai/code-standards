/** @fileoverview require-hook-memo-justification — the documentation and executable examples of `@sarj/require-hook-memo-justification`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_HOOK_MEMO_JUSTIFICATION_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Require an adjacent justification comment on useMemo and useCallback.",
  rationale:
    "Memoization adds dependency bookkeeping and the risk of a stale value, and it is usually unnecessary. Naming the measured cost or the reference-equality need next to the hook lets a reviewer judge it and lets the next reader remove it when the need goes away.",
  remediation: "Compute the value directly or on the server; if the memo is needed, add a comment on the line above that states why (profiling result, reference equality).",
  category: "maintainability",
  requiresTypeInformation: false,
  autofix: "safe",
  limitations: [
    "The autofix unwraps plain useCallback calls with empty dependencies when a local arrow only reads an earlier React ref in the same function and is only called directly. It skips typed calls, calls with comments and rewrites that would orphan the React import.",
    "Enabled at error level in the strict preset so React Compiler and non-compiler apps alike document why manual memoization is retained.",
    "Only `useMemo` and `useCallback` imported from `react` (named, aliased, default or namespace) are checked.",
    "A memo is accepted without a comment when its result is used by identity: listed in a React hook dependency array (`useEffect`, `useLayoutEffect`, `useInsertionEffect`, `useMemo`, `useCallback`, `useImperativeHandle`), passed as any prop to a `...Provider` or `...Context` component or as a `value` to another component, passed as a callback `ref` or a `...Ref` prop, passed to a same-file `memo()` component, passed as an argument to a custom hook (other than `useState`, `useRef`, `useReducer`, `useMemo`, `useCallback`, `useId`, `useDebugValue`, `useEffectEvent`, `useActionState`, and the React effect/imperative-handle hooks), or returned from a custom hook (a function named `use...`). Uses in other files are not followed.",
    "Array arguments to plain functions and React initializer hooks (`useState`, `useReducer`, `useRef`) are not dependency lists.",
    "The justification is the contiguous comment block ending on the line above the statement (an `eslint-disable` line inside it does not break the block), a comment before the first argument, or a comment on the call's first line, matching `marker` (default words: profiling, referential or reference equality, memo, memoized, expensive, perf, stable, `why:`). Comments elsewhere in the callback do not count.",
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
