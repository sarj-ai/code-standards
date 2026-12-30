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
    "Consider a server component for initial data. In `useQuery`, `enabled` controls automatic reads but leaves cached data visible. Guard the output too if it must disappear. Pass `signal` to cancellable reads. Use `refetchInterval` for polling. Represent every input in a serializable `queryKey`. Functions in array keys serialize as null. Keep the reader stable between changes and advance a revision when the reader or snapshot changes at the same id. Keep sensitive data out of keys and scope local revisions to a private client. Keep the effect if you cannot represent the change safely. For manual retry or immediate fallback, set `retry: false`, disable focus and reconnect refetches, and use `networkMode: \"always\"` if the read must run even offline. Seed editable state in a child once. `staleTime: Infinity` keeps a successful result fresh until invalidated, but cannot guarantee a read runs only once.",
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
      title: "The effect guards against late previews and lets the user retry",
      outcome: "match",
      files: [
        PACKAGE,
        {
          path: "src/use-preview.ts",
          source: `"use client";
import { useEffect, useState } from "react";

type Reader = (id: string) => Promise<string>;

export function usePreview({ id, readPreview }: { id: string; readPreview: Reader }) {
  const [result, setResult] = useState<{ attempt: number; text: string } | null>(null);
  const [last, setLast] = useState({ id, readPreview, attempt: 0 });
  const changed = last.id !== id || last.readPreview !== readPreview;
  const attempt = changed ? last.attempt + 1 : last.attempt;
  if (changed) setLast({ id, readPreview, attempt });
  useEffect(() => {
    let current = true;
    const load = async () => {
      const preview = await readPreview(id);
      if (current) setResult({ attempt, text: preview });
    };
    load().catch(() => {
      if (current) setResult({ attempt, text: "Unavailable" });
    });
    return () => {
      current = false;
    };
  }, [id, readPreview, attempt]);
  const text = result?.attempt === attempt ? result.text : "Loading…";
  const retry = () => setLast((previous) => ({ ...previous, attempt: previous.attempt + 1 }));
  return { text, retry };
}
`,
        },
      ],
      focusPath: "src/use-preview.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "query-loads-the-answer",
      title: "A new reader gets a fresh preview even at the same id",
      outcome: "no-match",
      files: [
        PACKAGE,
        {
          path: "src/use-preview.ts",
          source: `"use client";
import { QueryClient, queryOptions, useQuery } from "@tanstack/react-query";
import { useState } from "react";

type Reader = (id: string) => Promise<string>;

export function usePreview({ id, readPreview }: { id: string; readPreview: Reader }) {
  const [client] = useState(() => new QueryClient());
  const [last, setLast] = useState({ id, readPreview, revision: 0 });
  const changed = last.id !== id || last.readPreview !== readPreview;
  const revision = changed ? last.revision + 1 : last.revision;
  if (changed) setLast({ id, readPreview, revision });

  const preview = useQuery(queryOptions({
    queryKey: ["preview", id, revision],
    queryFn: async () => await readPreview(id),
    gcTime: 0,
    networkMode: "always",
    refetchOnReconnect: false,
    refetchOnWindowFocus: false,
    retry: false,
    staleTime: Infinity,
  }), client);
  const text = preview.isPending ? "Loading…" : preview.data ?? "Unavailable";
  const retry = () => setLast((previous) => ({ ...previous, revision: previous.revision + 1 }));
  return { text, retry };
}
`,
        },
      ],
      focusPath: "src/use-preview.ts",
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
