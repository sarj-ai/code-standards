/** @fileoverview no-overlapping-state-reset-timer — the documentation and executable examples of `@sarj/no-overlapping-state-reset-timer`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_OVERLAPPING_STATE_RESET_TIMER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Avoid discarded timers that reset React state after a newer update.",
  rationale: "When a repeatable handler sets feedback state and schedules a delayed reset, a second invocation can leave the first timeout pending. The first timeout can then reset the newer feedback before its own display duration has elapsed.",
  remediation: "Retain the timer handle and clear any pending reset before scheduling another; clear it on unmount. Alternatively, use a distinct token for each update and schedule the reset in an effect with cleanup, so repeated updates rearm the timer.",
  category: "correctness",
  limitations: [
    "Reports discarded global setTimeout calls with an inline callback consisting solely of a constant-valued React useState setter call, preceded in the same function by a call to that setter with a different constant.",
    "This is a warning because the rule cannot prove that the handler is invoked again before the timer expires. It skips stored timer handles, updater functions, effect callbacks, test files, and generated files.",
  ],
  examples: [
    {
      id: "discarded-reset",
      title: "Feedback can be cleared by the previous invocation",
      outcome: "match",
      files: [{ path: "src/feedback.tsx", source: "import { useState } from 'react'; export function Feedback() { const [active, update] = useState(false); function show() { update(true); setTimeout(() => update(false), 2000); } return <button onClick={show}>{String(active)}</button>; }" }],
      focusPath: "src/feedback.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "effect-cleanup",
      title: "Rearm feedback with a distinct token and effect cleanup",
      outcome: "no-match",
      files: [{ path: "src/feedback.tsx", source: "import { useEffect, useState } from 'react'; export function Feedback() { const [token, update] = useState<symbol | null>(null); useEffect(() => { if (token === null) return; const timer = setTimeout(() => update(current => current === token ? null : current), 2000); return () => clearTimeout(timer); }, [token]); return <button onClick={() => update(Symbol())}>{String(token !== null)}</button>; }" }],
      focusPath: "src/feedback.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
