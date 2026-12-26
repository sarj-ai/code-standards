/** @fileoverview no-query-error-before-data — the documentation and executable examples of `@sarj/no-query-error-before-data`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_QUERY_ERROR_BEFORE_DATA_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Keep loaded TanStack Query data when a background refetch fails: test `isLoadingError`, not a bare `isError`.",
  rationale:
    "When a query that already has data fails a refetch (on window focus, after an invalidation, on an interval), TanStack Query keeps `data` and sets `isError`; it names that state `isRefetchError`. A component that shows its error view on `isError` before it reads `data`, by an early return or a JSX conditional, then replaces an open record, a list or a half-filled form with an error because one background request failed. Tests that only fail the first load never see it.",
  remediation:
    "Test `isLoadingError`, which is true only when there is an error and no data to show, or test `isError` together with `data === undefined` or with the kind of error when a refused read must hide the content. Keep cached content only on recognized temporary failures, and keep a refusal hidden across a following temporary outage until a fresh read succeeds. When old data would mislead, for example a list that gates a save or says what is missing, say so with `isLoadingError || isRefetchError`. Report a failed refetch beside the content. There is no autofix because what a failed refresh should show belongs to the feature.",
  category: "correctness",
  limitations: [
    "Only files that import from a `@tanstack/*-query` package are inspected, so a component that receives the result as a prop from another file and imports nothing from the package is missed.",
    "Reported: an `if` whose whole test is `result.isError` or an `isError` destructured from the result, that always exits, and that stands directly in a function body which later reads `data` as a property of the same result or as a sibling destructured with `isError`. A `switch` on `status` and a nested `if` are not followed.",
    "Also reported: a conditional expression whose whole test is that `isError`, whose first branch is a JSX element and whose other branch reads `data`, or a `const` computed from it in the same function. A branch that only prints something from `data` beside content that stays visible, such as a refresh time, is reported although nothing is lost. `isError ? undefined : data`, a note beside the content, and a branch after `isFetching` are not reported. A negated test (`!isError ? … : …`), `!isError && …` and an `isError` passed to another component as a prop are missed.",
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
    {
      id: "accepts-loading-error-branch",
      scenarioId: "conditional",
      title: "A conditional shows the error only when nothing loaded",
      outcome: "no-match",
      files: [{
        path: "call-notes.tsx",
        source: `import { useQuery } from "@tanstack/react-query";

export function CallNotes({ options }: { options: { queryKey: string[]; queryFn: () => Promise<string[]> } }) {
  const query = useQuery(options);
  const notes = query.data ?? [];
  return (
    <section>
      {query.isPending ? <p>Loading…</p> : query.isLoadingError ? (
        <p role="alert">The notes did not load.</p>
      ) : (
        <ul>{notes.map((note) => <li key={note}>{note}</li>)}</ul>
      )}
    </section>
  );
}
`,
      }],
      focusPath: "call-notes.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-error-branch-before-data",
      scenarioId: "conditional",
      title: "A conditional swaps the loaded notes for the error",
      outcome: "match",
      files: [{
        path: "call-notes.tsx",
        source: `import { useQuery } from "@tanstack/react-query";

export function CallNotes({ options }: { options: { queryKey: string[]; queryFn: () => Promise<string[]> } }) {
  const query = useQuery(options);
  const notes = query.data ?? [];
  return (
    <section>
      {query.isPending ? <p>Loading…</p> : query.isError ? (
        <p role="alert">The notes did not load.</p>
      ) : (
        <ul>{notes.map((note) => <li key={note}>{note}</li>)}</ul>
      )}
    </section>
  );
}
`,
      }],
      focusPath: "call-notes.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-refusal-hiding-error",
      scenarioId: "refusal",
      title: "A refusal hides cached notes across outages while a temporary failure keeps them",
      outcome: "no-match",
      files: [{
        path: "call-notes.tsx",
        source: `import { useQuery } from "@tanstack/react-query";

declare function isTemporaryError(error: unknown): boolean;
declare function readWithStickyRefusal<T>(read: () => Promise<T>): Promise<T>;

export function CallNotes({ options }: { options: { queryKey: string[]; queryFn: () => Promise<string[]> } }) {
  const notes = useQuery({ ...options, queryFn: () => readWithStickyRefusal(options.queryFn) });
  if (notes.isPending) return <p>Loading…</p>;
  if (notes.data === undefined || (notes.isError && !isTemporaryError(notes.error))) {
    return <p role="alert">The notes did not load.</p>;
  }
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
      id: "rejects-bare-error-on-refusal-view",
      scenarioId: "refusal",
      title: "A bare isError check hides loaded notes even on a temporary failure",
      outcome: "match",
      files: [{
        path: "call-notes.tsx",
        source: `import { useQuery } from "@tanstack/react-query";

export function CallNotes({ options }: { options: { queryKey: string[]; queryFn: () => Promise<string[]> } }) {
  const notes = useQuery(options);
  if (notes.isPending) return <p>Loading…</p>;
  if (notes.isError) return <p role="alert">The notes did not load.</p>;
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
