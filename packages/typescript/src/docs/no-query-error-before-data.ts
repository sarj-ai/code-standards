/** @fileoverview no-query-error-before-data — the documentation and executable examples of `@sarj/no-query-error-before-data`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_QUERY_ERROR_BEFORE_DATA_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Keep loaded TanStack Query data when a background refetch fails: exit on `isLoadingError`, not on a bare `isError`.",
  rationale:
    "When a query that already has data fails a refetch (on window focus, after an invalidation, on an interval), TanStack Query keeps `data` and sets `isError`; it names that state `isRefetchError`. A component that returns its error view on `isError` before it reads `data` then replaces an open record, a list or a half-filled form with an error because one background request failed. Tests that only fail the first load never see it.",
  remediation:
    "Exit on `isLoadingError`, which is true only when there is an error and no data to show, or test `isError` together with `data === undefined` or with the kind of error when a refused read must hide the content. When old data would mislead, for example a list that gates a save or says what is missing, say so with `isLoadingError || isRefetchError`. Report a failed refetch beside the content. There is no autofix because what a failed refresh should show belongs to the feature.",
  category: "correctness",
  limitations: [
    "Only files that import from a `@tanstack/*-query` package are inspected, so a component that receives the result as a prop from another file and imports nothing from the package is missed.",
    "Reported: an `if` whose whole test is `result.isError` or an `isError` destructured from the result, that always exits, and that stands directly in a function body which later reads `data` as a property of the same result or as a sibling destructured with `isError`. A conditional expression, a `switch` on `status` and a nested `if` are not followed.",
    "A query result is a variable initialised by a call to a hook, except names that end in `Queries` or `Mutation`, or a named parameter or prop with the type `Use…QueryResult`. A parameter with a hand-written type or destructured into `data` and `isError` is missed. A custom hook that wraps a mutation under another name, or already returns `isLoadingError` as `isError`, is reported although it is right.",
    "`useInfiniteQuery` also sets `isError` when only the next or previous page failed; `isRefetchError` is false then, and `isLoadingError` still marks a failed first load.",
    "Not reported: any compound test, such as `isError && data === undefined`, a function that reads `data` only before the exit, and a function that also exits on `isFetching` of the same result, alone or as one side of `||`, because it treats every fetch as a new load.",
  ],
  examples: [
    {
      id: "accepts-loading-error",
      title: "Only a failed first load replaces the content",
      outcome: "no-match",
      files: [{
        path: "call-notes.tsx",
        source: `import { useQuery } from "@tanstack/react-query";

export function CallNotes({ options }: { options: { queryKey: string[]; queryFn: () => Promise<string[]> } }) {
  const notes = useQuery(options);
  if (notes.isLoadingError) return <p role="alert">The notes did not load.</p>;
  if (notes.data === undefined) return <p>Loading…</p>;
  return (
    <ul>
      {notes.isRefetchError ? <li role="status">The notes could not be refreshed.</li> : null}
      {notes.data.map((note) => <li key={note}>{note}</li>)}
    </ul>
  );
}
`,
      }],
      focusPath: "call-notes.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-error-before-data",
      title: "One failed refetch replaces the loaded notes",
      outcome: "match",
      files: [{
        path: "call-notes.tsx",
        source: `import { useQuery } from "@tanstack/react-query";

export function CallNotes({ options }: { options: { queryKey: string[]; queryFn: () => Promise<string[]> } }) {
  const notes = useQuery(options);
  if (notes.isError) return <p role="alert">The notes did not load.</p>;
  if (notes.data === undefined) return <p>Loading…</p>;
  return <ul>{notes.data.map((note) => <li key={note}>{note}</li>)}</ul>;
}
`,
      }],
      focusPath: "call-notes.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
