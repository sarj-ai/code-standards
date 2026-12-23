/** @fileoverview no-unguarded-async-transition — the documentation and executable examples of `@sarj/no-unguarded-async-transition`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNGUARDED_ASYNC_TRANSITION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Handle a rejected `await` inside an async React Transition Action.",
  rationale:
    "A Server Action rejects when the connection drops or a deploy replaced it, even if it returns its own errors as values. React rethrows a rejection from a `useTransition()` Action while rendering, so the nearest error boundary replaces the page and the text typed on it is lost. A rejection from the standalone `startTransition` only reaches the global error handler, so the page says nothing.",
  remediation:
    "Wrap the Action's work in `try`/`catch`, or start it through a shared hook that catches, and tell the user what could not be confirmed. Pass Next.js navigation signals on with `unstable_rethrow` first. There is no autofix because the message belongs to the feature.",
  category: "correctness",
  limitations: [
    "Only inline async Actions passed to React's `startTransition` or the second value of `useTransition()` are inspected, and each Action is reported once, at its first unguarded `await`.",
    "An Action with a `catch` or a `.catch(handler)` anywhere is trusted, even if another `await` stands outside it or the `catch` throws again. `Promise.allSettled` and a helper in the same file that handles its own rejections are trusted too.",
    "TanStack Query's `refetch`, `refetchQueries`, `resetQueries`, `invalidateQueries`, `cancelQueries`, `prefetchQuery` and `prefetchInfiniteQuery` are recognised by name and trusted unless the call sets `throwOnError: true`.",
    "An imported helper or a callback prop that handles its own rejections is still reported, because its body is not visible here. A local helper made by an unknown wrapper call is trusted.",
    "Not reported: an awaited optional call such as `send?.()`, `await import(...)`, an awaited conditional or logical expression, and an async helper in the same file that returns a promise without awaiting it.",
  ],
  examples: [
    {
      id: "accepts-failure-shown-in-place",
      title: "The failure is shown in place",
      outcome: "no-match",
      files: [{
        path: "invite-button.tsx",
        source: `import { useState, useTransition } from "react";

export function InviteButton({ invite }: { invite: () => Promise<void> }) {
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();
  const submit = () => {
    startTransition(async () => {
      try {
        await invite();
      } catch {
        setError("Could not confirm that the invite was sent.");
      }
    });
  };
  return <button disabled={isPending} onClick={submit}>{error ?? "Invite"}</button>;
}
`,
      }],
      focusPath: "invite-button.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-lost-rejection",
      title: "A dropped connection replaces the page",
      outcome: "match",
      files: [{
        path: "invite-button.tsx",
        source: `import { useTransition } from "react";

export function InviteButton({ invite }: { invite: () => Promise<void> }) {
  const [isPending, startTransition] = useTransition();
  const submit = () => {
    startTransition(async () => {
      await invite();
    });
  };
  return <button disabled={isPending} onClick={submit}>Invite</button>;
}
`,
      }],
      focusPath: "invite-button.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
