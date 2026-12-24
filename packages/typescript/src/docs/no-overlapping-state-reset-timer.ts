/** @fileoverview no-overlapping-state-reset-timer — the documentation and executable examples of `@sarj/no-overlapping-state-reset-timer`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_OVERLAPPING_STATE_RESET_TIMER_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Avoid discarded timers that reset React state or DOM classes after a newer update.",
  rationale: "When a repeatable handler sets feedback state or adds a feedback class to a persistent DOM element and schedules a delayed reset, a second invocation can leave the first timeout pending. The first timeout can then reset the newer feedback before its own display duration has elapsed.",
  remediation: "Retain the timer handle and clear any pending reset before scheduling another; clear it on unmount when owned by a component. For DOM feedback, retain one timer per element (for example, in a WeakMap), replacing it on every highlight. Alternatively, use a distinct token for each update and schedule the reset in an effect with cleanup, so repeated updates rearm the timer.",
  category: "correctness",
  limitations: [
    "Reports discarded global setTimeout calls with an inline callback consisting solely of a constant-valued React useState setter call, preceded in the same function by a call to that setter with a different constant.",
    "A constant is a literal, a template without expressions, undefined, or a name bound earlier in the file by a const declaration to one of those literals.",
    "Also reports adjacent classList.add and discarded global setTimeout statements in a function when the callback only removes the same static class from the same existing DOM element. Allows a sole isConnected guard on that element and skips an explicit early return when the class is already present.",
    "The receiver must be a stable local const document.getElementById result or a function-local let initialized to null and then assigned before the class addition. Each assignment must occur in that function and select a document.getElementById result or a const for-of entry over document.querySelectorAll. Both lookups require an unshadowed document. A local const query result may be read only as the loop iterable. Direct eval that can access the let prevents proving its assignments.",
    "For React state, does not recognise code that prevents a second invocation, such as an early return while the state is set or a control disabled by it.",
    "Does not report an effect that clears its timer but depends on a primitive state value. Setting the same value again does not rerun that effect, so store a new object or symbol for each update.",
    "Skips stored timer handles, updater functions, effect callbacks, test files, and generated files.",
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
      id: "discarded-class-reset",
      scenarioId: "dom-class",
      title: "An earlier timer can remove the renewed DOM highlight",
      outcome: "match",
      files: [{ path: "src/highlight.ts", source: "export function highlight(id: string) { const element = document.getElementById(id); if (!element) return; element.classList.add('highlight'); setTimeout(() => { if (element.isConnected) element.classList.remove('highlight'); }, 2000); }" }],
      focusPath: "src/highlight.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "per-element-class-reset",
      scenarioId: "dom-class",
      title: "Replace the pending expiry for the same DOM element",
      outcome: "no-match",
      files: [{ path: "src/highlight.ts", source: "const timers = new WeakMap<Element, ReturnType<typeof setTimeout>>(); export function highlight(id: string) { const element = document.getElementById(id); if (!element) return; clearTimeout(timers.get(element)); element.classList.add('highlight'); const timer = setTimeout(() => { element.classList.remove('highlight'); timers.delete(element); }, 2000); timers.set(element, timer); }" }],
      focusPath: "src/highlight.ts",
      expectedCount: 0,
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
