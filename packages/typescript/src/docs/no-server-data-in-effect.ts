/** @fileoverview no-server-data-in-effect — the documentation and executable examples of `@sarj/no-server-data-in-effect`. */
import type { RuleDocumentation } from "../documentation.js";

const PACKAGE = {
  path: "package.json",
  source: '{"private":true,"dependencies":{"@tanstack/react-query":"5.90.0","react":"19.2.0"}}',
} as const;

export const NO_SERVER_DATA_IN_EFFECT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Load server data with a query or in the server component, not in an effect that puts it into state.",
  rationale:
    "An effect that awaits server data and stores the answer rebuilds a query by hand. It needs its own guard against old answers, error state and retry, and without the guard a slow old answer replaces a newer one. Nothing is cached, so every mount loads again, and the request only starts after the first render.",
  remediation:
    "Use `useQuery` with the inputs in `queryKey`, and pass the `signal` of `queryFn` to the read if it takes one. Put the condition that starts the effect into `enabled`. If the page needs the data at once, load it in the server component and pass it as a prop. For polling, use `refetchInterval` instead of `setInterval`. When every read hands out something new, such as the next task to rate, set `staleTime: Infinity`, so that a refetch doesn't swap it. If the answer fills a form or other state people edit, do the same, and render a child with the data as its first state once it is there.",
  category: "correctness",
  limitations: [
    "A call counts as a server read when its name says so (`get`, `list`, `load`, `fetch`, `find`, `read`, `query` or `search` first, or `Fetch` last) and it comes from another module of the project or from a prop. A helper in the same file that calls `fetch` counts too.",
    "The answer must reach a `useState` or `useReducer` setter of the same component, directly, through variables, or through functions in the same file.",
    "Only reports in packages that depend on `@tanstack/react-query` or `swr`.",
    "Not reported: reads that take a file or an element, names that speak of browser things such as storage, devices, permissions, fonts or sign-in, names that also write such as `getOrCreateDraft`, and a prop called just `load`. An answer that is only passed to another awaited call, such as `await saveDrafts(drafts)`, doesn't count as stored.",
    "A project function that never leaves the browser, such as `getAvatarUrl` that computes a hash, is reported when its name doesn't show that. Disable the rule there with a reason.",
    "Not found: reads with other names such as `latestReceipt`, reads from packages or from the result of a hook, reads that only start from `setTimeout` (even with no delay) or an event, and answers passed to a prop callback, to an object of setters, or to a function that receives the setter.",
    "A loader in `useCallback` that an effect starts is reported at the effect; other rules can report the same loader at its own line.",
    "Effects that `no-manual-async-state-triplet` reports, and `fetch` written inside the effect, which `no-client-side-data-fetching` reports, are left to those rules.",
  ],
  examples: [
    {
      id: "action-answer-in-state",
      title: "The effect loads the approvers and stores them",
      outcome: "match",
      files: [
        PACKAGE,
        {
          path: "src/approvers.tsx",
          source: `"use client";
import { useEffect, useState } from "react";

import { listApprovers } from "./approver-actions";

export function Approvers({ scenarioId }: { scenarioId: string }) {
  const [names, setNames] = useState<readonly string[]>([]);
  useEffect(() => {
    let current = true;
    const load = async () => {
      const found = await listApprovers(scenarioId);
      if (current) setNames(found);
    };
    load().catch(console.error);
    return () => {
      current = false;
    };
  }, [scenarioId]);
  return <p>{names.join(", ")}</p>;
}
`,
        },
      ],
      focusPath: "src/approvers.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "query-loads-the-answer",
      title: "A query loads them, once per scenario",
      outcome: "no-match",
      files: [
        PACKAGE,
        {
          path: "src/approvers.tsx",
          source: `"use client";
import { useQuery } from "@tanstack/react-query";

import { listApprovers } from "./approver-actions";

export function Approvers({ scenarioId }: { scenarioId: string }) {
  const { data: names = [] } = useQuery({
    queryKey: ["approvers", scenarioId],
    queryFn: () => listApprovers(scenarioId),
  });
  return <p>{names.join(", ")}</p>;
}
`,
        },
      ],
      focusPath: "src/approvers.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "file-preview",
      title: "A chosen file can't be part of a query key",
      outcome: "no-match",
      files: [
        PACKAGE,
        {
          path: "src/preview.tsx",
          source: `"use client";
import { useEffect, useState } from "react";

import { readPreview } from "./read-preview";

export function Preview({ file }: { file: File }) {
  const [text, setText] = useState("");
  useEffect(() => {
    let current = true;
    const load = async () => {
      const preview = await readPreview(file);
      if (current) setText(preview);
    };
    load().catch(console.error);
    return () => {
      current = false;
    };
  }, [file]);
  return <pre>{text}</pre>;
}
`,
        },
      ],
      focusPath: "src/preview.tsx",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
