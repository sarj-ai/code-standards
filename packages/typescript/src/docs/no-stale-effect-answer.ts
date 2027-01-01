/** @fileoverview no-stale-effect-answer — the documentation and executable examples of `@sarj/no-stale-effect-answer`. */
import type { RuleDocumentation } from "../documentation.js";

export const NO_STALE_EFFECT_ANSWER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Drop the answer to a request that an effect sent for an older value before it reaches state.",
  rationale:
    "An effect that sends a changing value runs again when that value changes, but the first request is still on its way. If its answer arrives last, the screen shows the rows of the old value under the new one, and nothing corrects it. Clearing a timer in the cleanup stops only requests that haven't been sent yet.",
  remediation:
    "Start the effect with `let current = true`, set it to false in the cleanup, and check it after the last await, in the success path and in the `catch`. If a button starts the same loader, a flag in the effect can't cover it: count the requests in a ref instead, remember the number before the await, and store the answer only if the number is still the same. Don't number a poll: when answers take longer than the interval, none would ever be stored. When an interval starts a loader outside the effect, keep the newest key in a ref, and store the answer only if the ref still equals the key the request was sent with. You can also store the answer together with its key and compare the key while rendering. An `AbortSignal` that the cleanup aborts saves work, but the abort rejects the old call and lands in `catch`, so check `signal.aborted` there before you store a fallback.",
  category: "correctness",
  limitations: [
    "A prop that another file passes doesn't count, because this file can't show whether it changes while the component is mounted. A value counts when it is `useState` or `useReducer` state that something else than this effect or an effect with an empty dependency list sets, when it comes from `useSearchParams`, or when it is a prop or hook parameter that this same file gives such a value, unless a `key` on the element or around it changes with the value. Something computed from these values counts too.",
    "Props count only when the component takes them apart in its parameter list. Values from hooks of the project, from `useParams` and from the `params` of a page don't count.",
    "The value must be in the dependency list and must reach the arguments of the awaited call. A value that only decides whether to send the request, or that only a method earlier in the chain receives, doesn't count.",
    "The answer must reach a `useState` or `useReducer` setter. An answer that only decides which constant is stored isn't found.",
    "Any check after the last await that might notice a new run keeps the rule silent: a flag that another function writes, a variable of the effect, a counter or key in a ref, `signal.aborted`, or a function from another file. The rule doesn't prove that the check works. A ref that holds only true or false is no guard when every run sets it back or only another effect clears it.",
    "Also silent when the answer is stored beside or under its key, when the component compares the stored answer with the key, and when a ref or a busy state lets only one request run at a time.",
    "For failures, the rule reads `catch` clauses and the function given to `.catch`, not the second function of `.then` or a helper that the handler calls.",
    "A guard is missed, and the effect is reported, when it is a named function given to `.then` that throws or a row picked with `find` by the key.",
    "Silent when an updater adds the answer to what is already stored or passes the previous value to any function, even one that only compares the two, when a stored object also holds a request number or token of this run, and when the call writes: by its name, such as `saveDraft` or `updateOrder`, or by a method other than GET or a `.post` call, unless the path names a query, such as `/api/search`.",
    "`no-client-side-data-fetching` can report the same `fetch`. That rule is about when loading starts, and this one is about the order of the answers, so moving the request to the server repairs both and a flag repairs only this one.",
    "Next.js runs Server Actions one after the other, so their older answer can't arrive last. The rule stays silent for functions imported from a path with the word `action` or `actions`. An action imported under another path is still reported.",
    "Also reported although it is safe: a key taken out of the answer by destructuring, a key compared by a child or a helper, a queue that runs one request at a time, a control that is disabled during the request, a value that is set only once, a request with its own cancel method, and a check in a `switch`.",
    "Work passed to a helper from another file isn't followed, unless its name says it is a debounce or a throttle. The same race in an event handler isn't reported, and when two effects start the same function, only the first effect is.",
    "Effects that `no-server-data-in-effect` reports are left to that rule.",
  ],
  examples: [
    {
      id: "unguarded-search",
      title: "The rows of an older query can replace the newer ones",
      outcome: "match",
      files: [
        {
          path: "src/search.tsx",
          source: `"use client";
import { useEffect, useState } from "react";

import { searchOrders } from "./orders";

export function Search() {
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState<readonly string[]>([]);
  useEffect(() => {
    const timer = setTimeout(async () => {
      setRows(await searchOrders(query));
    }, 200);
    return () => {
      clearTimeout(timer);
    };
  }, [query]);
  return (
    <>
      <input onChange={(event) => { setQuery(event.target.value); }} value={query} />
      <p>{rows.join(", ")}</p>
    </>
  );
}
`,
        },
      ],
      focusPath: "src/search.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "guarded-search",
      title: "The cleanup marks the older run, and its answer is dropped",
      outcome: "no-match",
      files: [
        {
          path: "src/search.tsx",
          source: `"use client";
import { useEffect, useState } from "react";

import { searchOrders } from "./orders";

export function Search() {
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState<readonly string[]>([]);
  useEffect(() => {
    let current = true;
    const timer = setTimeout(async () => {
      const found = await searchOrders(query);
      if (current) setRows(found);
    }, 200);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [query]);
  return (
    <>
      <input onChange={(event) => { setQuery(event.target.value); }} value={query} />
      <p>{rows.join(", ")}</p>
    </>
  );
}
`,
        },
      ],
      focusPath: "src/search.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "shared-loader",
      title: "A loader that a button also starts stores every answer",
      scenarioId: "shared-loader",
      outcome: "match",
      files: [
        {
          path: "src/tickets.tsx",
          source: `"use client";
import { useCallback, useEffect, useState } from "react";

import { fetchTickets } from "./tickets-client";

export function Tickets() {
  const [team, setTeam] = useState("sales");
  const [tickets, setTickets] = useState<readonly string[]>([]);
  const load = useCallback(async () => {
    setTickets(await fetchTickets(team));
  }, [team]);
  useEffect(() => {
    load().catch(console.error);
  }, [load]);
  return (
    <>
      <input onChange={(event) => { setTeam(event.target.value); }} value={team} />
      <button onClick={() => { load().catch(console.error); }} type="button">{tickets.length}</button>
    </>
  );
}
`,
        },
      ],
      focusPath: "src/tickets.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "numbered-loader",
      title: "A loader that a button also starts counts its requests",
      scenarioId: "shared-loader",
      outcome: "no-match",
      files: [
        {
          path: "src/tickets.tsx",
          source: `"use client";
import { useCallback, useEffect, useRef, useState } from "react";

import { fetchTickets } from "./tickets-client";

export function Tickets() {
  const [team, setTeam] = useState("sales");
  const [tickets, setTickets] = useState<readonly string[]>([]);
  const request = useRef(0);
  const load = useCallback(async () => {
    request.current += 1;
    const mine = request.current;
    const found = await fetchTickets(team);
    if (mine === request.current) setTickets(found);
  }, [team]);
  useEffect(() => {
    load().catch(console.error);
  }, [load]);
  return (
    <>
      <input onChange={(event) => { setTeam(event.target.value); }} value={team} />
      <button onClick={() => { load().catch(console.error); }} type="button">{tickets.length}</button>
    </>
  );
}
`,
        },
      ],
      focusPath: "src/tickets.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
