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
    "A click handler that reads server data into state rebuilds a query by hand: a loading flag, an error state, and a counter so that a slow old answer doesn't replace a newer one. That counter is easy to forget. Nothing is cached, so opening the same row twice loads it twice.",
  remediation:
    "Let the handler store only what was selected or opened, such as an id. Load the data with `useQuery`, with the selection in `queryKey` and in `enabled`. Read `isFetching`, `error` and `data` from the query. When each row keeps its own answer, move the row into a component with its own query. After a write, call `invalidateQueries` instead of the loader. If an old answer would be wrong, for example in a check before a deletion, set `staleTime: 0` and `gcTime: 0`, and keep the button disabled while `isFetching` or `error`. If each read hands out something new, such as the next card, set `staleTime: Infinity` so that only the user asks for another one.",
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
      title: "The handler loads the calls and keeps the order of answers itself",
      outcome: "match",
      files: [
        PACKAGE,
        {
          path: "src/recent-calls.tsx",
          source: `"use client";
import { useRef, useState } from "react";

import { listCalls } from "./call-actions";

export function RecentCalls({ numbers }: { numbers: readonly string[] }) {
  const [calls, setCalls] = useState<readonly string[]>([]);
  const newest = useRef(0);
  const show = async (number: string) => {
    newest.current += 1;
    const request = newest.current;
    const found = await listCalls(number);
    if (request === newest.current) setCalls(found);
  };
  return (
    <>
      {numbers.map((number) => (
        <button key={number} onClick={() => show(number)} type="button">{number}</button>
      ))}
      <p>{calls.join(", ")}</p>
    </>
  );
}
`,
        },
      ],
      focusPath: "src/recent-calls.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "query-for-the-selection",
      title: "The handler stores the number, and a query loads its calls",
      outcome: "no-match",
      files: [
        PACKAGE,
        {
          path: "src/recent-calls.tsx",
          source: `"use client";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { listCalls } from "./call-actions";

export function RecentCalls({ numbers }: { numbers: readonly string[] }) {
  const [selected, setSelected] = useState("");
  const { data: calls = [] } = useQuery({
    queryKey: ["calls", selected],
    queryFn: () => listCalls(selected),
    enabled: selected !== "",
  });
  return (
    <>
      {numbers.map((number) => (
        <button key={number} onClick={() => { setSelected(number); }} type="button">{number}</button>
      ))}
      <p>{calls.join(", ")}</p>
    </>
  );
}
`,
        },
      ],
      focusPath: "src/recent-calls.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
