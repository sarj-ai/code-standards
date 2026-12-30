/** @fileoverview no-server-data-in-handler — the documentation and executable examples of `@sarj/no-server-data-in-handler`. */
import type { RuleDocumentation } from "../documentation.js";

const PACKAGE = {
  path: "package.json",
  source: '{"private":true,"dependencies":{"@tanstack/react-query":"5.90.0","react":"19.2.0"}}',
} as const;

export const NO_SERVER_DATA_IN_HANDLER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Let a handler store what was selected and load the server data for it with a query.",
  rationale:
    "A click handler that reads server data into state needs to track loading, errors and request order. Without an ordering guard a late answer can replace the current one.",
  remediation:
    "Keep the handler if callers await completion or failure. Only the currently observed query reaches render, so keep the handler when failures from superseded requests must still propagate. Otherwise store the selection and give `useQuery` a serializable `queryKey` covering all inputs. Use `enabled` to control reads. Guard the output separately if cached data must be hidden. For a fresh check on every opening, increment an opening number in the key, even for the same id. Scope that counter to a private client. Neither `staleTime: 0` nor `gcTime: 0` separates active requests. For one attempt per opening, turn off retries and background refresh. Block while checking. If the read resolves with an error object, throw in `queryFn` so the query reports failure. In Next.js, pass `unstable_rethrow` from `next/navigation` to `useReview` so redirects and `notFound()` reach the router during render before you handle ordinary failures. On advisory failure, show a warning and let the user continue. For a required check, wait for explicit approval from the current request and enforce it on the server. After a write, invalidate affected shared queries. For independent requests per click, consider a mutation.",
  category: "correctness",
  limitations: [
    "Which calls count as a server read is the same as in `no-server-data-in-effect`: the name starts with `get`, `list`, `load` or the like, and the function comes from another module of the project or from a prop.",
    "Reported only when the handler also keeps a loading or error state, compares a `useRef(0)` counter, or runs the read in `useTransition`.",
    "A hook can return a handler directly or as a property of an object. Callers may await a fresh result or a failure even for an unchanged selection. The rule skips a read when the handler stores and returns the same local answer or fields of it. This exception does not cover wrapped setter values, dynamic keys, internal helpers or button clicks.",
    "Not reported: handlers that also write, wait for something else, or pass the answer to a form, player, router, message or parent. The same goes for state that starts from a prop, that people edit afterwards, or that grows with each answer, such as `load more`.",
    "Loaders that an effect, a query or a mutation of the component starts are left to `no-server-data-in-effect`, even when a handler calls them too.",
    "Reported although a plain query doesn't fit: a snapshot that must stay as it was, a paid read that must run once per click (use `useMutation`), and an answer that also moves a wizard to the next step. Disable the rule there with a reason.",
    "A secret that is shown once must not stay in a cache. Disable the rule there with a reason.",
    "Not found: `useReducer`, setters that come from another component or hook, and loading states whose name and value don't say so.",
  ],
  examples: [
    {
      id: "answer-kept-by-hand",
      title: "The handler guards the check against late replies",
      outcome: "match",
      files: [
        PACKAGE,
        {
          path: "src/use-review.ts",
          source: `"use client";
import { useRef, useState } from "react";

import { getApproval } from "./approval-actions";

export function useReview(required: boolean) {
  const [answer, setAnswer] = useState<boolean | "failed" | null>(null);
  const newest = useRef(0);
  const open = (id: string) => {
    newest.current += 1;
    const request = newest.current;
    setAnswer(null);
    const load = async () => {
      const approved = await getApproval(id);
      if (approved !== true && approved !== false) throw new TypeError("Check unavailable");
      if (request === newest.current) setAnswer(approved);
    };
    load().catch(() => {
      if (request === newest.current) setAnswer("failed");
    });
  };
  return {
    open,
    disabled: answer === null || (required && answer !== true),
    warning: answer === "failed" ? "Check unavailable" : null,
  };
}
`,
        },
      ],
      focusPath: "src/use-review.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "query-for-the-selection",
      title: "Each opening gets its own check and preserves the failure policy",
      outcome: "no-match",
      files: [
        PACKAGE,
        {
          path: "src/use-review.ts",
          source: `"use client";
import { QueryClient, queryOptions, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { getApproval } from "./approval-actions";

export function useReview(required: boolean, rethrowNavigation?: (error: unknown) => void) {
  const [client] = useState(() => new QueryClient());
  const [selection, select] = useState({ id: "", opening: 0 });
  const open = (id: string) => select((last) => ({ id, opening: last.opening + 1 }));
  const { id, opening } = selection;
  const check = useQuery(queryOptions({
    queryKey: ["approval", id, opening],
    queryFn: async () => {
      const approved = await getApproval(id);
      if (approved !== true && approved !== false) throw new TypeError("Check unavailable");
      return approved;
    },
    enabled: opening > 0,
    gcTime: 0,
    networkMode: "always",
    refetchOnReconnect: false,
    refetchOnWindowFocus: false,
    retry: false,
    staleTime: Infinity,
  }), client);
  if (check.isError) rethrowNavigation?.(check.error);
  return {
    open,
    disabled: check.isPending || check.isFetching || (required && !(check.isSuccess && check.data)),
    warning: check.isError ? "Check unavailable" : null,
  };
}
`,
        },
      ],
      focusPath: "src/use-review.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
