/** @fileoverview no-query-write-over-running-fetch — the documentation and executable examples of `@sarj/no-query-write-over-running-fetch`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_QUERY_WRITE_OVER_RUNNING_FETCH_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Cancel or restart a running fetch when `setQueryData` writes the answer of a save.",
  rationale:
    "TanStack Query refetches on window focus, on mount, on an interval and after an invalidation, and `setQueryData` does not stop a fetch that is already running. A fetch that started before a save can therefore finish after the write and put the old answer back: the switch flips back, the new row disappears, or polling stops because the old answer says the work is done. The value then stays wrong until the next refetch. The TanStack documentation cancels running fetches before an optimistic write for this reason; a write after a successful save runs into the same fetch. Tests that answer every request at once never see it.",
  remediation:
    "Call `cancelQueries` with the same key before the write, or `invalidateQueries` with it after the write. A shared helper that cancels, writes, and restarts the read when one was running keeps both the saved value and the changes that the cancelled read would have brought. When the cached list may not be loaded yet, return `undefined` from the updater instead of starting from an empty list, or the one new row is cached as the whole list. There is no autofix because the updater, the key and the wanted refetch belong to the feature.",
  category: "correctness",
  limitations: [
    "Only files that import from a `@tanstack/*-query` package are inspected. A write in a file that only receives the client is missed.",
    "Not reported: a write in a block, or inside a block, that also calls `cancelQueries`, `invalidateQueries`, `refetchQueries`, `resetQueries` or `isFetching`; a call inside a nested branch, `catch` or callback does not count, a `finally` does. The rule does not compare the keys.",
    "Not reported: a callback of a mutation whose `onMutate` or `onSettled` cancels or invalidates, a write inside a `queryFn`, and a write to a client created with `new` in the same file.",
    "A file that contains `skipToken`, `staleTime: Infinity`, `staleTime: \"static\"` or `enabled: false` is skipped, because it keeps client state in the cache. A fetched query in the same file is missed.",
    "A helper that only writes is reported even when each of its callers cancels first.",
  ],
  examples: [
    {
      id: "accepts-cancel-before-write",
      title: "The running read is cancelled before the saved value is written",
      outcome: "no-match",
      files: [{
        path: "use-save-name.ts",
        source: `import { useQueryClient } from "@tanstack/react-query";

export function useSaveName(save: (name: string) => Promise<string>) {
  const client = useQueryClient();
  return async (name: string) => {
    const saved = await save(name);
    await client.cancelQueries({ queryKey: ["name"] });
    client.setQueryData(["name"], saved);
  };
}
`,
      }],
      focusPath: "use-save-name.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-write-over-running-fetch",
      title: "A read that started before the save can put the old name back",
      outcome: "match",
      files: [{
        path: "use-save-name.ts",
        source: `import { useQueryClient } from "@tanstack/react-query";

export function useSaveName(save: (name: string) => Promise<string>) {
  const client = useQueryClient();
  return async (name: string) => {
    client.setQueryData(["name"], await save(name));
  };
}
`,
      }],
      focusPath: "use-save-name.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
