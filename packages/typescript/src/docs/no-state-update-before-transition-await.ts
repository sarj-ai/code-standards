/** @fileoverview no-state-update-before-transition-await — the documentation and executable examples of `@sarj/no-state-update-before-transition-await`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_STATE_UPDATE_BEFORE_TRANSITION_AWAIT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Move React state updates that must show immediately out of an async Transition Action, which holds them until it settles",
  rationale:
    "React holds every update scheduled inside an async Transition Action until the whole Action settles. A reset written before the first `await` therefore does not appear while the request is pending: the previous response, error or timer stays on screen next to the pending indicator.",
  remediation:
    "Call the setter before `startTransition` when it must show immediately, or after the `await` when it belongs with the result.",
  category: "correctness",
  limitations: [
    "Only inline async Actions passed to React's `startTransition` or the second value of `useTransition()` are inspected.",
    "Only unconditional `useState` setter statements before the first `await` are reported, including the leading statements of a top-level `try` block; conditional, nested and indirect writes are not.",
  ],
  examples: [
    {
      id: "accepts-reset-before-transition",
      title: "Reset before starting the Transition",
      outcome: "no-match",
      files: [{
        path: "send-button.tsx",
        source: `import { useState, useTransition } from "react";

export function SendButton({ send }: { send: () => Promise<string> }) {
  const [result, setResult] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();
  const submit = () => {
    setResult(null);
    startTransition(async () => {
      setResult(await send());
    });
  };
  return <button disabled={isPending} onClick={submit}>{result ?? "Send"}</button>;
}
`,
      }],
      focusPath: "send-button.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-reset-inside-action",
      title: "Reset inside the Action before its first await",
      outcome: "match",
      files: [{
        path: "send-button.tsx",
        source: `import { useState, useTransition } from "react";

export function SendButton({ send }: { send: () => Promise<string> }) {
  const [result, setResult] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();
  const submit = () => {
    startTransition(async () => {
      setResult(null);
      setResult(await send());
    });
  };
  return <button disabled={isPending} onClick={submit}>{result ?? "Send"}</button>;
}
`,
      }],
      focusPath: "send-button.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
